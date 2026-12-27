"""Tool del gestor de incidencias: `GET /api/incidents/{id}` y `GET /api/incidents` (solo lectura).

Contexto de campos y valores: `CONTEXT-gestor-incidencias.es.md`. Los enumerados son los de la propia API.
"""

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from app.agent.operational_api import OperationalApi
from app.agent.tools import ToolResult, tool_result
from app.incident_models import Branch, IncidentCategory, IncidentOrigin, IncidentStatus

PATH = "/api/incidents"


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

    `title` y `description` se descartan a propósito: son texto libre que puede llevar datos de un cliente, y la
    respuesta del agente se guarda en su trace.
    """

    model_config = ConfigDict(extra="ignore")

    id: int
    status: IncidentStatus
    category: IncidentCategory
    origin: IncidentOrigin
    branch: Branch
    created_at: AwareDatetime
    updated_at: AwareDatetime


_facts_list = TypeAdapter(list[IncidentFacts])


def lookup_incidents(query: IncidentQuery, api: OperationalApi, token: str | None) -> ToolResult:
    arguments = query.model_dump(mode="json", exclude_none=True)
    if query.incident_id is not None:
        response = api.get(f"{PATH}/{query.incident_id}", token, resource_id=query.incident_id)
        payload = [response.body]
    else:
        response = api.get(PATH, token, params=arguments)
        payload = response.body
    if response.outcome != "success":
        return tool_result("incidents", arguments, response)
    try:
        facts = _facts_list.validate_python(payload)
    except ValidationError:
        return tool_result("incidents", arguments, response, outcome="invalid_response")
    items = [item.model_dump(mode="json") for item in facts]
    # La fuente tiene que haber respondido a lo que se le ha preguntado.
    expected = {"id": query.incident_id} if query.incident_id is not None else arguments
    if any(item[field] != value for item in items for field, value in expected.items()):
        return tool_result("incidents", arguments, response, outcome="invalid_response")
    return tool_result("incidents", arguments, response, items)
