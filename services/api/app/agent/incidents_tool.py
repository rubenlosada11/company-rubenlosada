"""Consulta del gestor de incidencias con las tools MCP `get_incident` y `list_incidents` (solo lectura).

Contexto de campos y valores: `CONTEXT-gestor-incidencias.es.md`. Los enumerados son los de la propia API.
"""

from collections.abc import Sequence
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.agent.mcp_client import McpResponse, McpTools
from app.agent.tools import MAX_LISTED, ToolResult, tool_result
from app.incident_models import Branch, IncidentCategory, IncidentOrigin, IncidentStatus


class IncidentFilters(BaseModel):
    """Los filtros que admite la API. Se combinan con AND."""

    model_config = ConfigDict(extra="forbid")

    status: IncidentStatus | None = Field(
        default=None, description="open=abierta, in_progress=en curso, resolved=resuelta, discarded=descartada."
    )
    category: IncidentCategory | None = Field(
        default=None,
        description=(
            "lost_parcel=paquete perdido, delivery_failure=fallo de entrega, inventory_discrepancy=descuadre de "
            "inventario, carrier_issue=problema del transportista, returns_issue=problema en una devolución, "
            "warehouse_incident=incidente en almacén, system_failure=fallo de sistema, client_complaint=queja de una "
            "empresa cliente, other=otra."
        ),
    )
    origin: IncidentOrigin | None = Field(
        default=None, description="Quién la reportó: customer=cliente, branch=sede, internal=interno."
    )
    branch: Branch | None = Field(
        default=None,
        description=(
            "Sede. Los Ángeles y Zaragoza tienen almacén (…_warehouse) y oficina (…_office): si la pregunta solo dice "
            "la ciudad, haz una consulta por cada una."
        ),
    )


class IncidentQuery(IncidentFilters):
    """Entrada: una incidencia por su número o una búsqueda con filtros."""

    incident_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def number_wins(self) -> "IncidentQuery":
        """Con número, los filtros sobran: el estado que mencione la pregunta es justo lo que hay que comprobar."""
        if self.incident_id is not None:
            self.status = self.category = self.origin = self.branch = None
        return self


class IncidentFacts(BaseModel):
    """Salida: los campos con valores cerrados y las fechas, con los nombres de la API.

    El servidor MCP no envía `title` ni `description`: son texto libre que puede llevar datos de un cliente. Si algún día
    los enviara, aquí se descartarían, porque la respuesta del agente se guarda en su trace.
    """

    model_config = ConfigDict(extra="ignore")

    id: int
    status: IncidentStatus
    category: IncidentCategory
    origin: IncidentOrigin
    branch: Branch
    created_at: AwareDatetime
    updated_at: AwareDatetime


class IncidentPage(BaseModel):
    total: int = Field(ge=0)
    incidents: list[IncidentFacts]


def lookup_incidents(queries: Sequence[IncidentQuery], mcp: McpTools) -> list[ToolResult]:
    responses = mcp.call([_tool_call(query) for query in queries])
    return [_result(query, response) for query, response in zip(queries, responses, strict=True)]


def _tool_call(query: IncidentQuery) -> tuple[str, dict[str, Any]]:
    arguments = query.model_dump(mode="json", exclude_none=True)
    return ("get_incident", arguments) if "incident_id" in arguments else (
        "list_incidents",
        {**arguments, "limit": MAX_LISTED},
    )


def _result(query: IncidentQuery, response: McpResponse) -> ToolResult:
    arguments = query.model_dump(mode="json", exclude_none=True)
    if response.outcome != "success":
        return tool_result("incidents", arguments, response)
    try:
        if query.incident_id is not None:
            page = IncidentPage(total=1, incidents=[IncidentFacts.model_validate(response.data)])
        else:
            page = IncidentPage.model_validate(response.data)
    except ValidationError:
        return tool_result("incidents", arguments, response, outcome="invalid_response")
    items = [item.model_dump(mode="json") for item in page.incidents]
    # La fuente tiene que haber respondido a lo que se le ha preguntado.
    expected = {"id": query.incident_id} if query.incident_id is not None else arguments
    matches = all(item[field] == value for item in items for field, value in expected.items())
    if not matches or len(items) != min(page.total, MAX_LISTED):
        return tool_result("incidents", arguments, response, outcome="invalid_response")
    return tool_result("incidents", arguments, response, items, page.total)
