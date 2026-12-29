"""Servidor MCP de TrackFlow: Streamable HTTP + OAuth. Arranque: `uv run --env-file .env trackflow-mcp`."""

import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx2
import uvicorn
from fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from trackflow_mcp.api import TrackFlowApi
from trackflow_mcp.auth import ResourceAuth, ToolPolicy, ToolScopeGuard
from trackflow_mcp.config import ConfigError, Settings
from trackflow_mcp.tools import incidents, inventory

INSTRUCTIONS = """\
Herramientas de TrackFlow, empresa de logística de última milla y almacenes en Los Ángeles (EE. UU.) y Zaragoza (España).

- Incidencias: consultar, contar, registrar y cambiar de estado. Se identifican por su `id` numérico.
- Inventario: consultar SKUs y su stock por almacén. Es de solo lectura.

Cada tool exige su propio scope OAuth, indicado en su descripción. Los errores empiezan por un código estable, p. ej.
`incident_not_found: …`. Si una llamada falla, no des por hecho el cambio."""


def create_mcp(auth: ResourceAuth, api: TrackFlowApi) -> FastMCP:
    mcp = FastMCP(
        "TrackFlow",
        instructions=INSTRUCTIONS,
        middleware=[ToolPolicy(auth)],
        # Un fallo no previsto llega al cliente sin detalles internos.
        mask_error_details=True,
    )
    incidents.register(mcp, api)
    inventory.register(mcp, api)
    return mcp


async def health(_: Request) -> JSONResponse:
    """Comprobación de vida. Pública y sin datos."""
    return JSONResponse({"status": "ok"})


def create_app(settings: Settings, transport: httpx2.AsyncBaseTransport | None = None) -> Starlette:
    """Aplicación ASGI. `transport` sustituye la red hacia la API en los tests."""
    auth = ResourceAuth(settings)
    api = TrackFlowApi(settings, transport)
    mcp_app = create_mcp(auth, api).http_app(
        path=settings.path,
        # Sin sesiones: cada petición lleva su token y se atiende con su propia identidad (ver `auth.py`).
        stateless_http=True,
        # Respuestas JSON en vez de SSE: ninguna tool envía resultados parciales y algunos túneles no admiten SSE.
        json_response=True,
        # Solo peticiones dirigidas a la dirección del servidor o a este equipo (DNS rebinding).
        host_origin_protection=True,
        allowed_hosts=[urlsplit(settings.server_url).netloc],
        allowed_origins=list(settings.allowed_origins),
    )

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with mcp_app.lifespan(app):
            yield
        await api.aclose()

    middleware = []
    if settings.allowed_origins:
        middleware.append(
            Middleware(
                CORSMiddleware,
                allow_origins=list(settings.allowed_origins),
                allow_methods=["GET", "POST", "DELETE"],
                allow_headers=["*"],
                expose_headers=["WWW-Authenticate", "Mcp-Session-Id"],
            )
        )
    return Starlette(
        routes=[
            Route("/health", health),
            *auth.metadata_routes,
            # Todo lo demás exige token, también las rutas que no existen.
            Mount("/", app=ToolScopeGuard(mcp_app, auth)),
        ],
        middleware=middleware,
        lifespan=lifespan,
    )


# Más que los 60 s habituales de un proxy o un túnel. Con los 5 s de uvicorn, el proxy reutiliza conexiones que este
# servidor ya ha cerrado y el cliente ve un fallo de red.
KEEP_ALIVE_SECONDS = 75


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(name)s: %(message)s", stream=sys.stderr)
    logging.getLogger("trackflow").setLevel(logging.INFO)
    try:
        settings = Settings.from_env()
        app = create_app(settings)
    except ConfigError as error:
        sys.exit(f"El servidor MCP no puede arrancar: {error}")
    print(f"TrackFlow MCP: {settings.server_url} (emisor {settings.issuer})", file=sys.stderr)
    uvicorn.run(
        app, host=settings.host, port=settings.port, log_level="info", timeout_keep_alive=KEEP_ALIVE_SECONDS
    )


if __name__ == "__main__":
    main()
