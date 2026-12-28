"""Cliente MCP del agente: única vía por la que consulta las incidencias y el inventario.

El servidor es `mcps/trackflow-mcp`, por Streamable HTTP y protegido con OAuth. Las tools no están copiadas aquí: se
descubren en cada sesión con `langchain-mcp-adapters` y se invocan por su nombre.

- **Identidad:** la del propio agente (`client_credentials`), no la de quien pregunta. Pide siempre `SCOPES`, solo
  lectura, aunque el servidor ofrezca más: ni él ni una pregunta manipulada pueden crear o cambiar nada.
- **Token:** en memoria, se renueva al caducar y una vez si el servidor lo rechaza. Nunca va al estado, al trace ni al
  log. Solo viaja a `TRACKFLOW_MCP_URL`; el secreto, solo a `MCP_OAUTH_TOKEN_URL`. Sin proxies del entorno.
- **Tiempo:** `TIMEOUT_SECONDS` por cada `call()`, con el token, la conexión y todas sus consultas. Sin reintentos.
"""

import asyncio
import base64
import logging
import os
import re
import time
from collections.abc import AsyncGenerator, Awaitable, Iterator, Sequence
from dataclasses import dataclass, field
from ipaddress import ip_address
from typing import Any, Literal
from urllib.parse import quote_plus, urlsplit

import httpx
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.sessions import StreamableHttpConnection
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp import McpError
from pydantic import ValidationError

from app.security import ConfigError

logger = logging.getLogger("trackflow.agent")

SCOPES = "incidents:read inventory:read"
# Más que los 5 s que el servidor MCP espera a la API: así llega su error, que explica la causa.
TIMEOUT_SECONDS = 10.0
_EXPIRY_MARGIN_SECONDS = 30
_SERVER = "trackflow"

Outcome = Literal[
    "success",
    "not_found",
    "timeout",
    "connection_error",
    "authentication_error",
    "http_error",
    "invalid_response",
    "not_configured",
]
# La fuente no ha dado una respuesta válida. `not_found` no es un fallo: la fuente ha respondido que no existe.
FAILURES: frozenset[Outcome] = frozenset(
    {"timeout", "connection_error", "authentication_error", "http_error", "invalid_response", "not_configured"}
)

# Códigos del servidor (`mcps/trackflow-mcp/trackflow_mcp/errors.py`) con un significado propio. El resto, `http_error`.
_TOOL_ERRORS: dict[str, Outcome] = {
    "incident_not_found": "not_found",
    "product_not_found": "not_found",
    "backend_timeout": "timeout",
    "backend_unavailable": "connection_error",
    "backend_auth_error": "authentication_error",
    "insufficient_scope": "authentication_error",
}


@dataclass(frozen=True)
class McpSettings:
    url: str
    token_url: str
    client_id: str
    client_secret: str = field(repr=False)

    @classmethod
    def from_env(cls) -> "McpSettings | None":
        """`None` si no hay ninguna variable. A medias o con una URL no válida es un error."""
        names = ("TRACKFLOW_MCP_URL", "MCP_OAUTH_TOKEN_URL", "MCP_CLIENT_ID", "MCP_CLIENT_SECRET")
        values = {name: os.environ.get(name, "").strip() for name in names}
        if not any(values.values()):
            return None
        if missing := [name for name, value in values.items() if not value]:
            raise ConfigError(f"Conexión del agente con el servidor MCP incompleta. Falta: {', '.join(missing)}")
        for name in names[:2]:
            if not _is_safe_url(values[name]):
                raise ConfigError(f"{name} debe ser una URL https (o http en 127.0.0.1), sin usuario, `?` ni `#`")
        return cls(*values.values())


def _is_safe_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if not host or parts.port == 0 or parts.username or parts.query or parts.fragment:
            return False
    except ValueError:
        return False
    if parts.scheme == "https":
        return True
    try:
        loopback = host == "localhost" or ip_address(host).is_loopback
    except ValueError:
        loopback = False
    return parts.scheme == "http" and loopback


@dataclass(frozen=True)
class McpResponse:
    """`data` (el contenido estructurado de la tool) solo existe con `outcome == "success"`."""

    outcome: Outcome
    duration_ms: float
    # Código del servidor MCP o de este cliente. Nunca su mensaje.
    error_code: str | None = None
    data: Any = None


class McpFailure(Exception):
    def __init__(self, outcome: Outcome, code: str) -> None:
        super().__init__(code)
        self.outcome = outcome
        self.code = code


class ClientCredentialsAuth(httpx.Auth):
    """Obtiene el token con el mismo cliente HTTP (y su timeout) y lo añade a cada petición.

    No se usa `ClientCredentialsOAuthProvider` del SDK: pediría todos los scopes que anuncia el servidor, también los de
    escritura, y enviaría el secreto al emisor que el servidor diga.
    """

    def __init__(self, settings: McpSettings) -> None:
        self._settings = settings
        # Compartido entre hilos: se sustituye entero. Dos renovaciones simultáneas solo repiten una petición.
        self._cached: tuple[str, float] | None = None

    async def async_auth_flow(self, request: httpx.Request) -> AsyncGenerator[httpx.Request, httpx.Response]:
        for renew in (False, True):
            token = None if renew else self._valid_token()
            is_new = token is None
            if token is None:
                response = yield self._token_request()
                token = self._store(response.status_code, await response.aread())
            request.headers["Authorization"] = f"Bearer {token}"
            response = yield request
            if response.status_code != 401 or is_new:  # si acaba de emitirse, pedir otro no lo arregla
                return

    def _valid_token(self) -> str | None:
        cached = self._cached
        return cached[0] if cached and time.monotonic() < cached[1] else None

    def _token_request(self) -> httpx.Request:
        settings = self._settings
        credentials = f"{quote_plus(settings.client_id)}:{quote_plus(settings.client_secret)}"  # RFC 6749 §2.3.1
        return httpx.Request(
            "POST",
            settings.token_url,
            headers={
                "Authorization": f"Basic {base64.b64encode(credentials.encode()).decode()}",
                "Accept": "application/json",
            },
            # `resource` (RFC 8707): el token se pide para este servidor. Lo exige la especificación de MCP.
            data={"grant_type": "client_credentials", "scope": SCOPES, "resource": settings.url},
        )

    def _store(self, status: int, body: bytes) -> str:
        if status != 200:
            raise McpFailure("authentication_error" if status < 500 else "http_error", f"oauth_http_{status}")
        try:
            answer = httpx.Response(200, content=body).json()
            token, seconds = answer["access_token"], float(answer.get("expires_in", 60))
            if not isinstance(token, str) or not token:
                raise ValueError
        except (ValueError, TypeError, KeyError, AttributeError):
            raise McpFailure("authentication_error", "oauth_invalid_response") from None
        self._cached = (token, time.monotonic() + seconds - _EXPIRY_MARGIN_SECONDS)
        return token


async def _valid[T](answer: Awaitable[T]) -> T:
    """El SDK avisa con `RuntimeError` de una respuesta que no cumple el protocolo o el esquema de salida de la tool."""
    try:
        return await answer
    except RuntimeError:
        raise McpFailure("invalid_response", "mcp_invalid_response") from None


def _leaves(error: BaseException) -> Iterator[BaseException]:
    """El SDK trabaja con grupos de tareas: el fallo real llega dentro de uno o varios `ExceptionGroup`."""
    if isinstance(error, BaseExceptionGroup):
        for inner in error.exceptions:
            yield from _leaves(inner)
    else:
        yield error


def _classify(error: Exception) -> tuple[Outcome, str] | None:
    """`None`: no es un fallo previsto de la conexión, sino un bug."""
    for leaf in _leaves(error):
        if isinstance(leaf, McpFailure):
            return leaf.outcome, leaf.code
        if isinstance(leaf, httpx.HTTPStatusError):
            status = leaf.response.status_code
            return ("authentication_error" if status in (401, 403) else "http_error"), f"mcp_http_{status}"
        if isinstance(leaf, (TimeoutError, httpx.TimeoutException)):
            return "timeout", "mcp_timeout"
        if isinstance(leaf, httpx.TransportError):
            return "connection_error", "mcp_unreachable"
        if isinstance(leaf, McpError):
            return "http_error", "mcp_protocol_error"
        if isinstance(leaf, ValidationError):
            return "invalid_response", "mcp_invalid_response"
    return None


class McpTools:
    """Tools del servidor MCP. `transport` permite sustituir la red en los tests."""

    def __init__(self, settings: McpSettings | None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._connection: StreamableHttpConnection | None = None
        if settings is None:
            logger.warning("Agente: sin servidor MCP configurado, no puede consultar incidencias ni inventario.")
            return
        self._connection = {
            "transport": "streamable_http",
            "url": settings.url,
            "auth": ClientCredentialsAuth(settings),
            "timeout": TIMEOUT_SECONDS,
            "sse_read_timeout": TIMEOUT_SECONDS,
            "httpx_client_factory": self._http_client,
        }

    def call(self, calls: Sequence[tuple[str, dict[str, Any]]]) -> list[McpResponse]:
        """Invoca cada `(tool, argumentos)` en una sola sesión y devuelve sus respuestas en el mismo orden.

        Nunca lanza por un fallo de la fuente: lo clasifica en `outcome`. Si la conexión se corta a medias, conserva las
        respuestas que ya habían llegado. Es síncrono: los nodos del grafo también lo son.
        """
        if self._connection is None:
            return [McpResponse("not_configured", 0.0, "not_configured") for _ in calls]
        responses: list[McpResponse] = []
        start = time.perf_counter()
        try:
            asyncio.run(self._run(self._connection, calls, responses))
        except Exception as error:
            failure = _classify(error)
            if failure is None:
                raise
            duration_ms = _elapsed_ms(start) - sum(response.duration_ms for response in responses)
            for _ in calls[len(responses) :]:
                responses.append(McpResponse(failure[0], round(max(duration_ms, 0), 1), failure[1]))
                duration_ms = 0
        for (name, _), response in zip(calls, responses, strict=True):
            if response.outcome in FAILURES:
                # Sin argumentos, mensajes ni cabeceras.
                logger.error("Agente: tool MCP %s: %s (%s)", name, response.outcome, response.error_code)
        return responses

    @staticmethod
    async def _run(
        connection: StreamableHttpConnection,
        calls: Sequence[tuple[str, dict[str, Any]]],
        responses: list[McpResponse],
    ) -> None:
        start = time.perf_counter()  # la primera consulta incluye el token, la conexión y el descubrimiento
        limit = asyncio.timeout(TIMEOUT_SECONDS)
        unreadable = False

        async def on_message(message: object) -> None:
            nonlocal unreadable
            if isinstance(message, Exception):  # respuesta ilegible: el SDK la notifica aquí y seguiría esperando
                unreadable = True
                limit.reschedule(asyncio.get_running_loop().time())

        client = MultiServerMCPClient({_SERVER: {**connection, "session_kwargs": {"message_handler": on_message}}})
        try:
            async with limit, client.session(_SERVER, auto_initialize=False) as session:
                await _valid(session.initialize())
                tools = {tool.name: tool for tool in await load_mcp_tools(session)}
                for name, arguments in calls:
                    outcome, code, data = await _invoke(tools.get(name), name, arguments)
                    responses.append(McpResponse(outcome, _elapsed_ms(start), code, data))
                    start = time.perf_counter()
        except TimeoutError:
            if unreadable:
                raise McpFailure("invalid_response", "mcp_invalid_response") from None
            raise

    def _http_client(
        self,
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout | None = None,
        auth: httpx.Auth | None = None,
    ) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers=headers,
            timeout=timeout,
            auth=auth,
            transport=self._transport,
            follow_redirects=False,
            trust_env=False,
        )


async def _invoke(
    tool: BaseTool | None, name: str, arguments: dict[str, Any]
) -> tuple[Outcome, str | None, dict[str, Any] | None]:
    if tool is None:
        return "http_error", "mcp_tool_not_offered", None
    try:
        message = await _valid(
            tool.ainvoke({"type": "tool_call", "id": name, "name": name, "args": arguments})
        )
    except McpFailure as failure:
        return failure.outcome, failure.code, None
    if message.status == "error":  # `código: explicación`
        code = str(message.text).partition(":")[0]
        if not re.fullmatch(r"[a-z_]{1,40}", code):
            code = "unknown_error"
        return _TOOL_ERRORS.get(code, "http_error"), code, None
    return "success", None, (message.artifact or {}).get("structured_content")


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)
