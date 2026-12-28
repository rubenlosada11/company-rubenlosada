"""Autenticación y autorización con MCP Auth (`mcpauth`). El servidor es un *Resource Server*: no emite tokens.

1. `ToolScopeGuard` (HTTP) aplica a cada petición el middleware Bearer de `mcpauth`: 401 si el token falta o no es
   válido y 403 si no tiene el scope de la tool que se quiere ejecutar. El discovery también exige un token válido.
2. `ToolPolicy` (MCP) vuelve a comprobar el scope justo antes de ejecutar la tool y registra la invocación. Es la segunda
   barrera: vale aunque el paso 1 leyera la petición de otra forma que el SDK de MCP.

La identidad está en un `ContextVar` de `mcpauth`, que solo es fiable si cada petición se atiende por separado: por eso el
servidor funciona sin sesiones (`stateless_http` en `server.py`).
"""

import json
import re
import time
from contextvars import ContextVar

import jwt
from fastmcp.exceptions import FastMCPError
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from mcpauth import MCPAuth
from mcpauth.config import AuthServerConfig, AuthServerType
from mcpauth.exceptions import (
    BearerAuthExceptionCode,
    MCPAuthBearerAuthException,
    MCPAuthTokenVerificationException,
    MCPAuthTokenVerificationExceptionCode,
)
from mcpauth.types import AuthInfo, ResourceServerConfig, ResourceServerMetadata
from mcpauth.utils import create_resource_metadata_endpoint, create_verify_jwt, fetch_server_config
from pydantic import ValidationError
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute
from starlette.types import ASGIApp, Message, Receive, Scope as ASGIScope, Send

from trackflow_mcp import audit
from trackflow_mcp.config import ConfigError, Settings
from trackflow_mcp.errors import ToolFailure
from trackflow_mcp.scopes import TOOL_SCOPES, Scope

# Margen para relojes desajustados al comprobar `exp`, `nbf` e `iat`. `mcpauth` da 60 s por defecto.
LEEWAY_SECONDS = 5
JWKS_TIMEOUT_SECONDS = 5
MAX_BODY_BYTES = 64 * 1024

# Token ya verificado de la petición en curso, también si después le falta un scope: identifica al cliente en el registro.
_verified: ContextVar[AuthInfo | None] = ContextVar("trackflow_verified_token", default=None)


def _invalid_token(reason: str) -> MCPAuthTokenVerificationException:
    return MCPAuthTokenVerificationException(MCPAuthTokenVerificationExceptionCode.INVALID_TOKEN, cause=reason)


class ResourceAuth:
    """Este servidor como recurso protegido: sus metadatos y el middleware que valida los tokens."""

    def __init__(self, settings: Settings) -> None:
        self._issuer = settings.issuer
        self._resource = settings.server_url
        self._metadata_url = create_resource_metadata_endpoint(settings.server_url)
        authorization_server = _discover(settings.issuer)
        # Un único cliente JWKS: guarda las claves 5 minutos y espera 30 s entre recargas por una clave desconocida. El
        # modo "jwt" de `mcpauth` crea uno por petición y las descargaría cada vez.
        self._verify_signature = create_verify_jwt(
            jwt.PyJWKClient(authorization_server.metadata.jwks_uri, timeout=JWKS_TIMEOUT_SECONDS), leeway=LEEWAY_SECONDS
        )
        self._mcp_auth = MCPAuth(
            protected_resources=ResourceServerConfig(
                metadata=ResourceServerMetadata(
                    resource=settings.server_url,
                    resource_name="TrackFlow MCP",
                    authorization_servers=[authorization_server],
                    scopes_supported=[scope.value for scope in Scope],
                    bearer_methods_supported=["header"],
                )
            )
        )

    @property
    def metadata_routes(self) -> list[BaseRoute]:
        """`/.well-known/oauth-protected-resource/<ruta>` (RFC 9728). Pública: es lo que lee un cliente sin token."""
        return list(self._mcp_auth.resource_metadata_router().routes)

    @property
    def current(self) -> AuthInfo | None:
        return self._mcp_auth.auth_info

    def middleware(self, app: ASGIApp, scope: Scope | None = None) -> ASGIApp:
        bearer = self._mcp_auth.bearer_auth_middleware(
            self.verify,
            resource=self._resource,
            audience=self._resource,
            required_scopes=[scope.value] if scope else None,
        )
        return bearer(app)

    def missing_scope_challenge(self, required: Scope, client: AuthInfo | None) -> str:
        """`WWW-Authenticate` de un 403 según RFC 6750 §3.1 y la especificación de MCP.

        `mcpauth` 0.2.0b1 usa ahí un código propio y no dice qué scope falta, así que un cliente estándar lo confunde con
        un token no válido. `scope` incluye los que ya tenía: el cliente pedirá un token nuevo con todos ellos.
        """
        granted = client.scopes if client else []
        scopes = " ".join(scope.value for scope in Scope if scope is required or scope.value in granted)
        return (
            f'Bearer error="insufficient_scope", error_description="Requires the {required.value} scope", '
            f'scope="{scopes}", resource_metadata="{self._metadata_url}"'
        )

    def verify(self, token: str) -> AuthInfo:
        """Firma, emisor y vigencia. La audiencia y los scopes los comprueba después el middleware de `mcpauth`."""
        # Antes que la firma: un token de otro emisor no debe provocar ninguna descarga de claves.
        try:
            claims = jwt.decode(token, options={"verify_signature": False})
        except jwt.PyJWTError as error:
            raise _invalid_token("no es un JWT") from error
        if claims.get("iss") != self._issuer:
            raise MCPAuthBearerAuthException(BearerAuthExceptionCode.INVALID_ISSUER)
        info = self._verify_signature(token)
        # `mcpauth` da por bueno un token sin `exp`, que no caducaría nunca.
        if info.claims.get("exp") is None:
            raise _invalid_token("no tiene fecha de caducidad")
        _verified.set(info)
        return info


def _discover(issuer: str) -> AuthServerConfig:
    try:
        config = fetch_server_config(issuer, type=AuthServerType.OIDC)
    except Exception as error:
        raise ConfigError(f"No se ha podido leer la configuración OIDC de {issuer}: {type(error).__name__}") from error
    if config.metadata.issuer != issuer:
        raise ConfigError(f"MCP_OAUTH_ISSUER es {issuer}, pero el proveedor se identifica como {config.metadata.issuer}")
    if not config.metadata.jwks_uri:
        raise ConfigError(f"{issuer} no publica sus claves (jwks_uri)")
    return config


def _called_tool(body: bytes) -> str | None:
    """Nombre de la tool si la petición es un `tools/call`."""
    try:
        message = json.loads(body)
        name = message["params"]["name"] if message["method"] == "tools/call" else None
    except (ValueError, KeyError, TypeError, RecursionError):  # lo último, con un JSON anidado miles de veces
        return None
    return name if isinstance(name, str) else None


async def _read(receive: Receive) -> bytes | None:
    """Cuerpo de la petición, o `None` si supera el límite."""
    body = b""
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return body
        body += message.get("body", b"")
        if len(body) > MAX_BODY_BYTES:
            return None
        if not message.get("more_body"):
            return body


class ToolScopeGuard:
    """ASGI: valida el token de toda petición y, si ejecuta una tool, exige su scope."""

    def __init__(self, app: ASGIApp, auth: ResourceAuth) -> None:
        self._auth = auth
        self._authenticated = auth.middleware(app)
        self._scoped = {scope: auth.middleware(app, scope) for scope in Scope}

    async def __call__(self, scope: ASGIScope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return  # no hay WebSocket
        start = time.perf_counter()
        body = await _read(receive) if scope["method"] == "POST" else b""
        if body is None:
            await JSONResponse({"error": "request_too_large"}, status_code=413)(scope, receive, send)
            return
        tool = _called_tool(body)
        pending: list[Message] = [{"type": "http.request", "body": body, "more_body": False}]

        async def replay() -> Message:
            return pending.pop() if pending else await receive()

        async def audited_send(message: Message) -> None:
            if message["type"] == "http.response.start" and message["status"] in (401, 403):
                challenge = dict(message["headers"]).get(b"www-authenticate", b"").decode("latin-1")
                code = re.search(r'error="([^"]+)"', challenge)
                client = _verified.get()
                audit.record(
                    # Solo nombres conocidos: antes de validar el token, el cuerpo es de cualquiera.
                    tool=tool if tool in TOOL_SCOPES else None,
                    client_id=client.client_id if client else None,
                    outcome="denied",
                    duration_ms=(time.perf_counter() - start) * 1000,
                    error_code=code[1] if code else None,
                    http_status=message["status"],
                )
                if message["status"] == 403 and required:
                    MutableHeaders(scope=message)["www-authenticate"] = self._auth.missing_scope_challenge(required, client)
            await send(message)

        _verified.set(None)
        required = TOOL_SCOPES.get(tool) if tool else None
        guard = self._scoped[required] if required else self._authenticated
        await guard(scope, replay, audited_send)


class ToolPolicy(Middleware):
    """MCP: comprueba el scope antes de ejecutar, unifica los errores y registra la invocación."""

    def __init__(self, auth: ResourceAuth) -> None:
        self._auth = auth

    async def on_call_tool(self, context: MiddlewareContext, call_next: CallNext):
        name = context.message.name
        client = self._auth.current
        start = time.perf_counter()
        code: str | None = None
        try:
            self._authorize(name, client)
            return await call_next(context)
        except ToolFailure as failure:
            code = failure.code
            raise
        except (ValidationError, FastMCPError) as error:
            failure = _invalid_arguments(error)
            code = failure.code
            raise failure from None
        except BaseException:
            code = "internal_error"
            raise
        finally:
            audit.record(
                tool=name if name in TOOL_SCOPES else None,
                client_id=client.client_id if client else None,
                outcome="error" if code else "ok",
                duration_ms=(time.perf_counter() - start) * 1000,
                error_code=code,
            )

    @staticmethod
    def _authorize(name: str, client: AuthInfo | None) -> None:
        required = TOOL_SCOPES.get(name)
        if required is None:
            raise ToolFailure(
                "unknown_tool",
                f"este servidor solo tiene {', '.join(TOOL_SCOPES)}. El inventario es de solo lectura: no hay ninguna tool "
                "que lo modifique.",
            )
        if client is None or required.value not in client.scopes:
            raise ToolFailure("insufficient_scope", f"esta tool requiere el scope {required.value}.")


def _invalid_arguments(error: Exception) -> ToolFailure:
    cause = error if isinstance(error, ValidationError) else error.__cause__
    if not isinstance(cause, ValidationError):
        return ToolFailure("internal_error", "la tool ha fallado por un error interno.")
    # Sin el valor recibido.
    reasons = [f"{'.'.join(map(str, item['loc'])) or 'argumentos'}: {item['msg']}" for item in cause.errors()]
    return ToolFailure("invalid_arguments", "; ".join(reasons))
