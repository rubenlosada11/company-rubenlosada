import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.agent.mcp_client import McpSettings
from app.agent.service import init_agent
from app.errors import UnexpectedErrorMiddleware, unexpected_error, validation_error
from app.routes import (
    agent,
    auth,
    incident_manager,
    incidents,
    inventory,
    knowledge,
    profiles,
    reporting,
    rfps,
    suppliers,
    tasks,
    telemetry,
    users,
)
from app.celery_app import log_task_queue_config
from app.security import ConfigError, check_auth_config
from app.services.email import check_email_config
from app.telemetry.config import log_telemetry_config
from app.telemetry.context import TelemetryContextMiddleware
from app.timing import RequestTimingMiddleware

# Orígenes del navegador autorizados (lista separada por comas). Por defecto, el backoffice local (puerto 3002).
DEFAULT_CORS_ORIGINS = "http://localhost:3002,http://127.0.0.1:3002"

# Logs propios (`trackflow.*`) a INFO, p. ej. el resumen de cada análisis de incidencias. El logger raíz no se toca.
trackflow_logger = logging.getLogger("trackflow")
if not trackflow_logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
    trackflow_logger.addHandler(handler)
    trackflow_logger.setLevel(logging.INFO)


class UTF8JSONResponse(JSONResponse):
    # Sin `charset`, Windows PowerShell 5.1 (Invoke-RestMethod) decodifica como ISO-8859-1: "MRW EspaÃ±a".
    media_type = "application/json; charset=utf-8"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        # Sin SECRET_KEY válida la API no arranca: mejor un error claro al iniciar que un 500 en el primer login.
        check_auth_config()
        # Igual con el email: clave de Resend sin remitente → error al arrancar, no en cada envío.
        check_email_config()
        # Y con la conexión del agente al servidor MCP, si está a medias o su URL no es válida.
        McpSettings.from_env()
    except ConfigError as error:
        # El servidor imprime además la traza del arranque fallido: esta línea deja el motivo a la vista.
        trackflow_logger.error("La API no puede arrancar: %s", error)
        raise
    # La telemetría nunca impide arrancar: solo avisa de lo que falta (p. ej. la clave de los seudónimos).
    log_telemetry_config()
    # La cola de tareas (Redis) tampoco: sin Redis la API arranca y solo el productor responde 503.
    log_task_queue_config()
    # El grafo del agente se compila aquí, una vez: si está mal construido, la API no arranca (AgentBuildError).
    init_agent()
    yield


app = FastAPI(
    title="TrackFlow API",
    description=(
        "Directorio de proveedores de TrackFlow (USA + Spain), analizador de incidencias de CX, gestor de "
        "incidencias, inventario unificado de los almacenes de Los Ángeles y Zaragoza (`/inventory`), telemetría "
        "(`/telemetry`) y reporte semanal de desempeño por almacén y cliente (`/reporting`), cuyo cálculo se encola "
        "en un worker de Celery y se consulta en `/tasks`, base de conocimiento comercial con RAG (`/knowledge`), agente de "
        "soporte con LangGraph (`/agent`) y recepción y análisis de solicitudes de propuesta (`/api/rfps`). "
        "Autenticación con Bearer JWT: `POST /auth/login` (o el botón «Authorize»)."
    ),
    version="0.1.0",
    default_response_class=UTF8JSONResponse,
    lifespan=lifespan,
)

# Se registra antes que CORS para quedar dentro de él (el último middleware añadido es el más externo): así el 500
# genérico de un error no controlado lleva las cabeceras CORS y el backoffice puede leerlo.
app.add_middleware(UnexpectedErrorMiddleware)

# Tiempo de cada petición (`app/timing.py`). Por fuera del anterior: registra el estado final, también el 500 genérico.
app.add_middleware(RequestTimingMiddleware)

# Correlación de la telemetría (`X-Request-Id`, `X-Session-Id`) y detección de ediciones directas de stock. Por fuera
# de los anteriores: también el 500 genérico lleva su `X-Request-Id`.
app.add_middleware(TelemetryContextMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.environ.get("CORS_ALLOWED_ORIGINS", DEFAULT_CORS_ORIGINS).split(",")
        if origin.strip()
    ],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    # `Authorization`: el backoffice envía el Bearer token. Sin cookies: no hace falta `allow_credentials`.
    # `X-Request-Id` y `X-Session-Id`: correlación de la telemetría (plan §8.2 y §8.3).
    allow_headers=["Content-Type", "Authorization", "X-Request-Id", "X-Session-Id"],
    # Sin `Content-Disposition`, el navegador no deja leer el nombre del fichero en la descarga de
    # /api/incidents/results/export. `X-Request-Id`: el backoffice lo une con su `form_submitted`.
    expose_headers=["Content-Disposition", "X-Request-Id"],
)

# Último análisis de incidencias correcto. Vive en memoria mientras la API está en marcha (un solo proceso).
app.state.ultimo_analisis = None

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(profiles.router)
app.include_router(suppliers.router)
app.include_router(incidents.router)
app.include_router(incident_manager.router)
app.include_router(inventory.router)
app.include_router(telemetry.router)
app.include_router(reporting.router)
app.include_router(tasks.router)
app.include_router(knowledge.router)
app.include_router(agent.router)
app.include_router(rfps.router)


# Errores que no gestiona ningún router (ver `app/errors.py`): 422 sin los valores recibidos y, como último recurso
# si algo falla fuera de `UnexpectedErrorMiddleware`, 500 genérico (Starlette lo ejecuta fuera de CORS).
app.add_exception_handler(RequestValidationError, validation_error)
app.add_exception_handler(Exception, unexpected_error)


class HealthResponse(BaseModel):
    status: Literal["ok"]


@app.get("/health", tags=["health"], response_model=HealthResponse)
def health() -> HealthResponse:
    """Comprobación de vida (healthcheck de Docker). Pública y sin datos."""
    return HealthResponse(status="ok")
