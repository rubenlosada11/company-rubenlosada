"""Tools del gestor de incidencias (`/api/incidents`)."""

from typing import Annotated, Any

import httpx2
from analisis_incidencias import gestor
from fastmcp import FastMCP
from pydantic import Field

from trackflow_mcp.api import TrackFlowApi
from trackflow_mcp.errors import ErrorCode, ToolFailure
from trackflow_mcp.schemas import (
    BRANCH_HELP,
    CATEGORY_HELP,
    ORIGIN_HELP,
    STATUS_HELP,
    Branch,
    Category,
    IncidentId,
    IncidentList,
    IncidentView,
    Origin,
    Status,
    parse,
    parse_list,
)

PATH = "/api/incidents"

_TRANSITIONS = "; ".join(f"{old} → {' o '.join(new)}" for old, new in gestor.TRANSICIONES.items() if new)


def _rejected(response: httpx2.Response, code: ErrorCode) -> ToolFailure:
    """400 de la API: `detail` es una lista de `{field, msg}` en español y sin los valores recibidos."""
    try:
        reasons = [f"{item['field']}: {item['msg']}" if item.get("field") else item["msg"] for item in response.json()["detail"]]
    except (ValueError, TypeError, KeyError, AttributeError):
        reasons = ["la API ha rechazado los datos."]
    return ToolFailure(code, " ".join(reasons))


def _expect(response: httpx2.Response, status: int) -> None:
    if response.status_code != status:
        raise ToolFailure("backend_error", f"respuesta inesperada de la API (HTTP {response.status_code}).")


def _not_found(incident_id: int) -> ToolFailure:
    return ToolFailure("incident_not_found", f"no existe ninguna incidencia con el id {incident_id}.")


def register(mcp: FastMCP, api: TrackFlowApi) -> None:
    @mcp.tool(
        title="Consultar una incidencia",
        description=(
            "Devuelve el estado actual de una incidencia de TrackFlow por su `id`, con su categoría, origen, sede y "
            "fechas. No devuelve el título ni la descripción, que pueden contener datos de clientes. No modifica nada. "
            "Requiere el scope `incidents:read`. Errores: `incident_not_found` si el id no existe."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def get_incident(incident_id: IncidentId) -> IncidentView:
        response = await api.request("GET", f"{PATH}/{incident_id}")
        if response.status_code == 404:
            raise _not_found(incident_id)
        _expect(response, 200)
        incident = parse(IncidentView, response)
        if incident.id != incident_id:
            raise ToolFailure("backend_error", "la API ha devuelto otra incidencia.")
        return incident

    @mcp.tool(
        title="Listar y contar incidencias",
        description=(
            "Cuenta las incidencias que cumplen los filtros (`total`) y devuelve las más recientes, hasta `limit`. Los "
            "filtros son opcionales y se combinan con AND; sin ninguno, cuenta todas. Los Ángeles y Zaragoza tienen "
            "almacén y oficina: para una ciudad entera, llama una vez por sede. No busca por texto. No modifica nada. "
            "Requiere el scope `incidents:read`."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def list_incidents(
        status: Annotated[Status | None, Field(description=STATUS_HELP)] = None,
        category: Annotated[Category | None, Field(description=CATEGORY_HELP)] = None,
        origin: Annotated[Origin | None, Field(description=ORIGIN_HELP)] = None,
        branch: Annotated[Branch | None, Field(description=BRANCH_HELP)] = None,
        limit: Annotated[int, Field(ge=1, le=100, description="Máximo de incidencias que se devuelven.")] = 20,
    ) -> IncidentList:
        filters: dict[str, Any] = {"status": status, "category": category, "origin": origin, "branch": branch}
        active = {name: value.value for name, value in filters.items() if value is not None}
        response = await api.request("GET", PATH, params=active)
        _expect(response, 200)
        incidents = parse_list(IncidentView, response)
        if any(getattr(item, name) != value for item in incidents for name, value in active.items()):
            raise ToolFailure("backend_error", "la API no ha aplicado los filtros.")
        return IncidentList(total=len(incidents), incidents=incidents[:limit])

    @mcp.tool(
        title="Registrar una incidencia",
        description=(
            "Registra una incidencia nueva en el gestor de TrackFlow y devuelve su `id`. Los cinco campos son "
            "obligatorios. Nace siempre en estado `open`; el id, el estado y las fechas los pone el servidor. Cada "
            "llamada crea una incidencia distinta: no la repitas si falla con `backend_timeout` sin comprobar antes con "
            "`list_incidents` si se creó. No se puede editar ni borrar después, solo cambiar su estado. Si la incidencia "
            "no es de una sede concreta, usa `branch=central`. Requiere el scope `incidents:write`. Errores: "
            "`invalid_arguments` con el motivo por campo."
        ),
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    )
    async def create_incident(
        title: Annotated[
            str, Field(min_length=1, max_length=gestor.LONGITUD_MAX_TITULO, description="Resumen en una línea.")
        ],
        description: Annotated[
            str, Field(min_length=1, max_length=gestor.LONGITUD_MAX_DESCRIPCION, description="Qué ha pasado.")
        ],
        category: Annotated[Category, Field(description=CATEGORY_HELP)],
        origin: Annotated[Origin, Field(description=ORIGIN_HELP)],
        branch: Annotated[Branch, Field(description=BRANCH_HELP)],
    ) -> IncidentView:
        body = {
            "title": title,
            "description": description,
            "category": category.value,
            "origin": origin.value,
            "branch": branch.value,
        }
        response = await api.request("POST", PATH, json=body)
        if response.status_code == 400:
            raise _rejected(response, "invalid_arguments")
        _expect(response, 201)
        return parse(IncidentView, response)

    @mcp.tool(
        title="Cambiar el estado de una incidencia",
        description=(
            f"Cambia el estado de una incidencia existente y devuelve cómo queda. Transiciones permitidas: {_TRANSITIONS}. "
            "`resolved` y `discarded` son finales: no se pueden deshacer. No cambia ningún otro campo. Requiere el scope "
            "`incidents:manage`. Errores: `incident_not_found` si el id no existe; `invalid_transition` si el cambio no "
            "está permitido desde su estado actual, con las opciones válidas."
        ),
        annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    )
    async def update_incident_status(
        incident_id: IncidentId, status: Annotated[Status, Field(description=f"Estado nuevo. {STATUS_HELP}")]
    ) -> IncidentView:
        response = await api.request("PATCH", f"{PATH}/{incident_id}/status", json={"status": status.value})
        if response.status_code == 404:
            raise _not_found(incident_id)
        if response.status_code == 400:  # el valor ya está validado: lo que falla es la transición
            raise _rejected(response, "invalid_transition")
        _expect(response, 200)
        return parse(IncidentView, response)
