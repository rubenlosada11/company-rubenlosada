"""Configuración por variables de entorno (ver `.env.example`)."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8100
DEFAULT_API_URL = "http://127.0.0.1:8000"
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class ConfigError(RuntimeError):
    """Configuración ausente o insegura: el servidor no arranca."""


@dataclass(frozen=True)
class Settings:
    # URL pública del endpoint MCP. Es también el identificador del recurso (RFC 9728) y la audiencia de los tokens.
    server_url: str
    # Emisor OIDC de confianza. Su JWKS y sus endpoints salen de `/.well-known/openid-configuration`.
    issuer: str
    # API de TrackFlow: en ella están el gestor de incidencias y el inventario.
    api_url: str
    # Cuenta de servicio con la que el servidor entra en la API. El token OAuth del cliente nunca se le reenvía.
    api_email: str
    api_password: str = field(repr=False)
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    # Orígenes de navegador autorizados (CORS). Vacío: ninguno; los clientes que no son un navegador no lo necesitan.
    allowed_origins: tuple[str, ...] = ()

    @property
    def path(self) -> str:
        return urlsplit(self.server_url).path

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        host = _text(env, "MCP_SERVER_HOST") or DEFAULT_HOST
        port = _port(_text(env, "MCP_SERVER_PORT"))
        server_url = _url("MCP_SERVER_URL", _text(env, "MCP_SERVER_URL") or f"http://127.0.0.1:{port}/mcp", secure=True)
        if urlsplit(server_url).path in ("", "/"):
            raise ConfigError("MCP_SERVER_URL debe incluir la ruta del endpoint, p. ej. https://mcp.ejemplo.com/mcp")
        api_url = _url("TRACKFLOW_API_URL", _text(env, "TRACKFLOW_API_URL") or DEFAULT_API_URL)
        if urlsplit(api_url).path:
            raise ConfigError("TRACKFLOW_API_URL debe ser la raíz de la API, sin ruta")
        return cls(
            server_url=server_url,
            issuer=_url("MCP_OAUTH_ISSUER", _required(env, "MCP_OAUTH_ISSUER"), secure=True),
            api_url=api_url,
            api_email=_required(env, "TRACKFLOW_API_EMAIL"),
            api_password=_required(env, "TRACKFLOW_API_PASSWORD"),
            host=host,
            port=port,
            allowed_origins=tuple(filter(None, map(str.strip, _text(env, "MCP_ALLOWED_ORIGINS").split(",")))),
        )


def _text(env: Mapping[str, str], name: str) -> str:
    return env.get(name, "").strip()


def _required(env: Mapping[str, str], name: str) -> str:
    value = _text(env, name)
    if not value:
        raise ConfigError(f"Falta {name}. Crea .env a partir de .env.example.")
    return value


def _port(raw: str) -> int:
    try:
        port = int(raw or DEFAULT_PORT)
    except ValueError:
        port = 0
    if not 0 < port < 65536:
        raise ConfigError("MCP_SERVER_PORT debe ser un puerto entre 1 y 65535")
    return port


def _url(name: str, value: str, secure: bool = False) -> str:
    """URL absoluta sin barra final. `secure`: exige HTTPS salvo en el propio equipo, porque por ella viajan tokens."""
    url = value.rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query or parts.fragment:
        raise ConfigError(f"{name} debe ser una URL http(s) absoluta, sin credenciales ni parámetros")
    if secure and parts.scheme != "https" and parts.hostname not in LOOPBACK:
        raise ConfigError(f"{name} debe usar https:// fuera de este equipo")
    return url
