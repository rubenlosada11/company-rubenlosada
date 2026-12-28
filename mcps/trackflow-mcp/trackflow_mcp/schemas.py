"""Datos de entrada y salida de las tools, con los nombres y valores de la API.

Incidencias: `CONTEXT-gestor-incidencias.es.md`; sus valores salen del paquete que usa la propia API
(`analisis_incidencias.gestor`). Inventario: `CONTEXT-gestor-inventario.es.md`.
"""

from enum import StrEnum
from typing import Annotated, Literal, TypeVar

import httpx2
from analisis_incidencias import gestor
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from trackflow_mcp.errors import ToolFailure

Category = StrEnum("Category", {value.upper(): value for value in gestor.CATEGORIAS})
Status = StrEnum("Status", {value.upper(): value for value in gestor.ESTADOS})
Origin = StrEnum("Origin", {value.upper(): value for value in gestor.ORIGENES})
Branch = StrEnum("Branch", {value.upper(): value for value in gestor.SEDES})
Warehouse = Literal["LA", "ZGZ"]

CATEGORY_HELP = (
    "lost_parcel=paquete extraviado; delivery_failure=fallo de entrega; inventory_discrepancy=diferencia entre el stock "
    "registrado y el físico; carrier_issue=problema del transportista (retraso, daño, SLA); returns_issue=problema en "
    "una devolución; warehouse_incident=incidente en almacén; system_failure=fallo de un sistema (WMS, integraciones); "
    "client_complaint=queja de una empresa cliente; other=ninguna de las anteriores."
)
STATUS_HELP = "open=registrada y sin asignar; in_progress=en gestión; resolved=resuelta; discarded=descartada."
ORIGIN_HELP = "Quién la reporta: customer=empresa cliente o consumidor; branch=personal de una sede; internal=interno."
BRANCH_HELP = "Sede: " + "; ".join(f"{value}={label}" for value, label in gestor.SEDES.items()) + "."

IncidentId = Annotated[int, Field(gt=0, description="Identificador numérico de la incidencia (`id`). Ejemplo: 12.")]
SkuId = Annotated[int, Field(gt=0, description="Identificador numérico del SKU (`id`), no su código.")]


class IncidentView(BaseModel):
    """Lo necesario para identificar una incidencia y conocer su estado.

    Sin `title` ni `description`: son texto libre que puede llevar datos personales de un cliente.
    """

    model_config = ConfigDict(extra="ignore")

    id: int
    status: Annotated[Status, Field(description=STATUS_HELP)]
    category: Annotated[Category, Field(description=CATEGORY_HELP)]
    origin: Annotated[Origin, Field(description=ORIGIN_HELP)]
    branch: Annotated[Branch, Field(description=BRANCH_HELP)]
    created_at: AwareDatetime
    updated_at: AwareDatetime


class IncidentList(BaseModel):
    total: int = Field(description="Incidencias que cumplen los filtros, aunque `incidents` traiga menos.")
    incidents: list[IncidentView] = Field(description="De la más reciente a la más antigua, hasta `limit`.")


class StockByWarehouse(BaseModel):
    LA: int = Field(description="Unidades en Los Ángeles.")
    ZGZ: int = Field(description="Unidades en Zaragoza.")


class ProductView(BaseModel):
    id: int
    name: str
    sku: str = Field(description="Código de SKU asignado por la marca. Ejemplo: CLT-SNK-W-42.")
    client_name: str = Field(description="Marca propietaria.")
    category: Literal["fashion", "electronics", "cosmetics"]
    warehouse: Warehouse = Field(description="Almacén en el que está registrado el SKU.")
    current_stock: int = Field(description="Unidades en `warehouse`: entradas menos salidas. Calculado, no editable.")
    stock_by_warehouse: StockByWarehouse = Field(description="Unidades en cada almacén. No se suman entre sí.")


class ProductList(BaseModel):
    total: int
    products: list[ProductView]


Model = TypeVar("Model", bound=BaseModel)


def parse(model: type[Model], response: httpx2.Response) -> Model:
    """Cuerpo de la respuesta como `model`. Lo que no cumple el contrato es un fallo de la API, no un dato."""
    return _checked(lambda: model.model_validate(response.json()))


def parse_list(model: type[Model], response: httpx2.Response) -> list[Model]:
    return _checked(lambda: [model.model_validate(item) for item in response.json()])


def _checked(read):
    try:
        return read()
    except (ValueError, TypeError, ValidationError):
        raise ToolFailure("backend_error", "la API de TrackFlow ha devuelto datos que no son válidos.") from None
