"""Reverse Logistics (Sofía Ramos): cuántas devoluciones, qué se hace con ellas y en cuánto tiempo."""

from app.rfp.contracts import Alert, Figure, RfpMetadata
from data.pipelines.rfp_intake.workers.base import START_DATE, Datum, Finding, Worker, WorkerOutput

# CONTEXT §5: ninguna propuesta puede prometer el procesamiento de devoluciones en menos de 48 horas.
MIN_PROCESSING_HOURS = 48

PROMPT = """\
Eres el analista de Reverse Logistics de TrackFlow. Lees los extractos de una solicitud de propuesta que afectan a las \
devoluciones para que el departamento pueda estimar el costo y el tiempo de procesarlas.

Busca estos datos. El volumen de pedidos no es el de devoluciones: no deduzcas uno del otro.
- `monthly_returns`: devoluciones al mes, o el porcentaje de pedidos que se devuelven.
- `return_tasks`: qué hay que hacer con cada devolución (inspección, reacondicionamiento, restock, destrucción…).
- `acceptance_criteria`: cómo se decide si un producto vuelve a la venta, se repara o se descarta.
- `processing_time`: cuánto puede tardar en procesarse una devolución. En `unit`, exactamente `horas` o `días`. El plazo que \
tiene el comprador para devolver no es esto.
- `origins`: desde qué países o zonas llegan las devoluciones.
- `start_date`: cuándo quiere empezar. La fecha límite de la propuesta no es la de inicio.\
"""


class ReverseOutput(WorkerOutput):
    monthly_returns: Finding | None
    return_tasks: Finding | None
    acceptance_criteria: Finding | None
    processing_time: Finding | None
    origins: Finding | None
    start_date: Finding | None


DATA = {
    "monthly_returns": Datum(
        "Devoluciones al mes", "¿Cuántas devoluciones recibe al mes, o qué porcentaje de los pedidos se devuelve?"
    ),
    "return_tasks": Datum("Tareas sobre las devoluciones", "¿Qué hay que hacer con cada producto devuelto?"),
    "acceptance_criteria": Datum(
        "Criterios de aceptación", "¿Con qué criterios se decide si un producto vuelve a la venta, se repara o se descarta?"
    ),
    "processing_time": Datum("Tiempo de procesamiento", "¿En cuánto tiempo espera que se procese una devolución?"),
    "origins": Datum("Origen de las devoluciones", "¿Desde qué países o zonas llegan las devoluciones?"),
    START_DATE: Datum("Inicio del servicio", "¿En qué fecha tiene que empezar la gestión de devoluciones?"),
}


def _hours(figure: Figure | None) -> float | None:
    if figure is None or figure.amount is None:
        return None
    unit = (figure.unit or "").strip().casefold()
    if unit.startswith(("hora", "hour", "h")):
        return figure.amount
    return figure.amount * 24 if unit.startswith(("día", "dia", "day")) else None


def review(figures: dict[str, Figure], metadata: RfpMetadata) -> list[Alert]:
    requested = figures.get("processing_time")
    hours = _hours(requested)
    if hours is None or hours >= MIN_PROCESSING_HOURS:
        return []
    return [
        Alert(
            rule="returns-sla-breach",
            message=(
                f"El cliente pide procesar las devoluciones en menos de {MIN_PROCESSING_HOURS} horas. TrackFlow no puede "
                "comprometerse a eso: hay que acordar otro plazo antes de la propuesta."
            ),
            evidence=requested.evidence,
        )
    ]


WORKER = Worker("reverse", PROMPT, ReverseOutput, DATA, review)
