"""Warehouse Operations (Ana Whitfield): qué hay que almacenar, dónde, con qué trabajo y desde cuándo."""

from app.rfp.contracts import Alert, Figure, RfpMetadata
from data.pipelines.rfp_intake.workers.base import MONTHLY_ORDERS, START_DATE, Datum, Finding, Worker, WorkerOutput

PROMPT = """\
Eres el analista de Warehouse Operations de TrackFlow. Lees los extractos de una solicitud de propuesta que afectan al almacén \
para que el departamento pueda estimar la capacidad, el costo por pallet o SKU y el tiempo de onboarding.

Busca estos datos. Un número de SKUs (referencias distintas) no dice cuántas unidades ni cuántos pallets hay: no los confundas.
- `stored_goods`: cuánto hay que almacenar (SKUs, pallets, unidades o metros).
- `monthly_orders`: pedidos que salen al mes. Nunca los SKUs.
- `location`: dónde quiere el almacén, solo si lo pide. La ciudad o la sede del cliente no es esto.
- `start_date`: cuándo quiere empezar a operar. La fecha límite de la propuesta no es la de inicio.
- `storage_conditions`: temperatura, seguridad, caducidad, mercancía peligrosa u otras condiciones especiales.
- `order_preparation`: picking, packing, etiquetado, kits u otras tareas que pide.\
"""


class WarehouseOutput(WorkerOutput):
    stored_goods: Finding | None
    monthly_orders: Finding | None
    location: Finding | None
    start_date: Finding | None
    storage_conditions: Finding | None
    order_preparation: Finding | None


DATA = {
    "stored_goods": Datum(
        "Mercancía que hay que almacenar", "¿Cuántos SKUs, unidades y pallets hay que almacenar, de media y en temporada alta?"
    ),
    MONTHLY_ORDERS: Datum("Pedidos al mes", "¿Cuántos pedidos al mes hay que preparar, de media y en temporada alta?"),
    "location": Datum("Ubicación del almacén"),
    START_DATE: Datum("Inicio de la operación", "¿En qué fecha tiene que estar operativo el almacén?"),
    "storage_conditions": Datum(
        "Condiciones de almacenamiento", "¿La mercancía necesita condiciones especiales (temperatura, seguridad, caducidad)?"
    ),
    "order_preparation": Datum("Preparación de pedidos"),
}


def review(figures: dict[str, Figure], metadata: RfpMetadata) -> list[Alert]:
    """TrackFlow solo almacena en Los Ángeles y en Zaragoza, y cada país tiene el suyo (CONTEXT.es.md)."""
    if metadata.client_country in ("US", "ES"):
        return []
    return [
        Alert(
            rule="warehouse-market",
            message=(
                "El cliente no es de Estados Unidos ni de España, o el documento no lo dice. Confirma en qué mercado quiere "
                "operar: TrackFlow tiene almacenes en Los Ángeles y Zaragoza."
            ),
        )
    ]


WORKER = Worker("warehouse", PROMPT, WarehouseOutput, DATA, review)
