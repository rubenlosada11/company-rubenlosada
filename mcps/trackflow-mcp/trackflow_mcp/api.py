"""Acceso a la API de TrackFlow (`services/api`), donde están el gestor de incidencias y el inventario.

**Solo salen las peticiones de `ALLOWED_ROUTES`.** La lista se comprueba en el transporte HTTP, por debajo de cualquier
tool: aunque alguien añada mañana una que intente escribir en el inventario, la petición se rechaza antes de llegar a la
red (`InventoryReadOnly`). La API no se modifica.

El servidor entra con su propia cuenta de servicio (`POST /auth/login`). El token OAuth del cliente se queda aquí:
reenviarlo a otro servicio está prohibido por la especificación de MCP y, además, la API no lo aceptaría.
"""

import re
from typing import Any

import anyio
import httpx2

from trackflow_mcp.config import Settings
from trackflow_mcp.errors import InventoryReadOnly, ToolFailure

TIMEOUT_SECONDS = 5.0

ALLOWED_ROUTES: tuple[tuple[str, str], ...] = (
    ("POST", r"/auth/login"),
    ("GET", r"/api/incidents"),
    ("POST", r"/api/incidents"),
    ("GET", r"/api/incidents/\d+"),
    # El estado solo se cambia por su endpoint de ciclo de vida.
    ("PATCH", r"/api/incidents/\d+/status"),
    ("GET", r"/inventory/products"),
    ("GET", r"/inventory/products/\d+"),
)


def check_route(method: str, path: str) -> None:
    if any(method == allowed and re.fullmatch(pattern, path, re.ASCII) for allowed, pattern in ALLOWED_ROUTES):
        return
    if method != "GET" and "inventory" in path.casefold():
        raise InventoryReadOnly(method, path)
    raise ToolFailure("operation_not_allowed", f"este servidor no puede hacer {method} {path}.")


def _origin(url: httpx2.URL) -> tuple[str, str, int | None]:
    return url.scheme, url.host, url.port


class AllowlistTransport(httpx2.AsyncBaseTransport):
    def __init__(self, transport: httpx2.AsyncBaseTransport, api_url: str) -> None:
        self._transport = transport
        self._origin = _origin(httpx2.URL(api_url))

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if _origin(request.url) != self._origin:  # el token de la cuenta de servicio solo viaja a la API
            raise ToolFailure("operation_not_allowed", "este servidor solo se conecta a la API de TrackFlow.")
        check_route(request.method, request.url.raw_path.partition(b"?")[0].decode("ascii"))
        return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        await self._transport.aclose()


class TrackFlowApi:
    def __init__(self, settings: Settings, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self._credentials = {"email": settings.api_email, "password": settings.api_password}
        self._client = httpx2.AsyncClient(
            base_url=settings.api_url,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            transport=AllowlistTransport(transport or httpx2.AsyncHTTPTransport(), settings.api_url),
        )
        self._token: str | None = None
        self._login_lock = anyio.Lock()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def request(self, method: str, path: str, **kwargs: Any) -> httpx2.Response:
        """Petición autenticada. Devuelve la respuesta si es 2xx o 4xx; los fallos del servicio son `ToolFailure`."""
        token = self._token or await self._login(None)
        response = await self._send(method, path, token, **kwargs)
        if response.status_code == 401:
            # La sesión ha caducado. La API lo comprueba antes de hacer nada, así que repetir es seguro también al escribir.
            response = await self._send(method, path, await self._login(token), **kwargs)
        if response.status_code in (401, 403):
            raise ToolFailure("backend_auth_error", "la API de TrackFlow ha rechazado la cuenta de servicio.")
        if response.status_code >= 500 or 300 <= response.status_code < 400:
            raise ToolFailure("backend_error", f"la API de TrackFlow ha fallado (HTTP {response.status_code}).")
        return response

    async def _login(self, stale: str | None) -> str:
        async with self._login_lock:
            if self._token is None or self._token == stale:
                self._token = None
                response = await self._send("POST", "/auth/login", None, json=self._credentials)
                if response.status_code != 200:
                    raise ToolFailure("backend_auth_error", "la cuenta de servicio no puede entrar en la API de TrackFlow.")
                self._token = response.json()["access_token"]
            return self._token

    async def _send(self, method: str, path: str, token: str | None, **kwargs: Any) -> httpx2.Response:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            return await self._client.request(method, path, headers=headers, **kwargs)
        except (httpx2.ConnectError, httpx2.ConnectTimeout):
            raise ToolFailure("backend_unavailable", "la API de TrackFlow no responde. No se ha hecho nada.") from None
        except httpx2.TransportError as error:
            # Ya conectado: la petición ha podido llegar. En una escritura no se puede afirmar ni que sí ni que no.
            doubt = "" if method == "GET" else " No se sabe si el cambio se ha aplicado: compruébalo antes de repetirlo."
            if isinstance(error, httpx2.TimeoutException):
                raise ToolFailure("backend_timeout", f"la API de TrackFlow no ha contestado a tiempo.{doubt}") from None
            raise ToolFailure("backend_unavailable", f"se ha cortado la conexión con la API.{doubt}") from None
