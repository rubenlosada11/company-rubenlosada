"""Cliente HTTP de solo lectura de los gestores de incidencias e inventario, para las tools del agente.

Los dos gestores son rutas de la propia API de TrackFlow (`/api/incidents`, `/inventory`). El agente las consulta por
HTTP y no en proceso: así pasa por su contrato, su autenticación y sus errores, igual que el backoffice.

- **Solo GET:** la clase no tiene ningún método que escriba.
- **Autenticación:** el Bearer token de quien pregunta. El agente nunca ve más que esa persona y no hay credenciales
  nuevas que guardar.
- **Timeout:** 5 s por fase (conexión, escritura y lectura). Sin reintentos.
- **URL:** `TRACKFLOW_API_URL` (por defecto, `http://127.0.0.1:8000`). Sin redirecciones ni proxies del entorno: el token
  solo viaja a esa dirección.
"""

import logging
import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx2

from app.security import ConfigError

logger = logging.getLogger("trackflow.agent")

DEFAULT_API_URL = "http://127.0.0.1:8000"
TIMEOUT_SECONDS = 5.0

Outcome = Literal[
    "success", "not_found", "timeout", "connection_error", "authentication_error", "http_error", "invalid_response"
]
# La fuente no ha dado una respuesta válida. `not_found` no es un fallo: la fuente ha respondido que no existe.
FAILURES: frozenset[Outcome] = frozenset(
    {"timeout", "connection_error", "authentication_error", "http_error", "invalid_response"}
)


@dataclass(frozen=True)
class ApiResponse:
    """`body` solo tiene sentido con `outcome == "success"`: en un fallo nunca hay datos."""

    outcome: Outcome
    http_status: int | None
    duration_ms: float
    body: Any = None


def get_api_url() -> str:
    url = (os.environ.get("TRACKFLOW_API_URL", "").strip() or DEFAULT_API_URL).rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc or parts.username or parts.query or parts.fragment:
        raise ConfigError("TRACKFLOW_API_URL debe ser la URL de la API, p. ej. http://127.0.0.1:8000")
    return url


class OperationalApi:
    def __init__(self, client: httpx2.Client | None = None) -> None:
        self._client = client or httpx2.Client(
            base_url=get_api_url(), timeout=TIMEOUT_SECONDS, follow_redirects=False, trust_env=False
        )

    def get(
        self,
        path: str,
        token: str | None,
        params: Mapping[str, str] | None = None,
        resource_id: int | None = None,
    ) -> ApiResponse:
        """GET a una ruta de la API. Nunca lanza por un fallo de la fuente: lo clasifica en `outcome`.

        `resource_id`: identificador pedido. Un 404 solo es `not_found` si la respuesta lo nombra (es lo que hacen los
        dos gestores); el 404 de una ruta que no existe es un error de configuración, no un dato.
        """
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        start = time.perf_counter()
        status: int | None = None
        body: Any = None
        try:
            response = self._client.get(path, params=params, headers=headers)
            status = response.status_code
            outcome, body = self._classify(response, resource_id)
        except httpx2.TimeoutException:
            outcome = "timeout"
        except httpx2.TransportError:
            outcome = "connection_error"
        duration_ms = round((time.perf_counter() - start) * 1000, 1)
        if outcome in FAILURES:
            # Sin cabeceras ni cuerpo: solo la ruta, el resultado y el código.
            logger.error("Agente: GET %s: %s (HTTP %s) en %.0f ms", path, outcome, status, duration_ms)
        return ApiResponse(outcome, status, duration_ms, body)

    @staticmethod
    def _classify(response: httpx2.Response, resource_id: int | None) -> tuple[Outcome, Any]:
        if response.status_code in (401, 403):
            return "authentication_error", None
        if response.status_code not in (200, 404):
            return "http_error", None
        try:
            body = response.json()
        except ValueError:
            return ("invalid_response" if response.status_code == 200 else "http_error"), None
        if response.status_code == 200:
            return "success", body
        detail = str(body.get("detail", "")) if isinstance(body, dict) else ""
        named = resource_id is not None and re.search(rf"(?<!\d){resource_id}(?!\d)", detail)
        return ("not_found" if named else "http_error"), None
