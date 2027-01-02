"""Last Mile and Carrier Management (Carlos Vega): cuánto se envía, adónde, en qué plazo y con qué transportistas."""

from app.rfp.contracts import Alert, Figure, RfpMetadata
from data.pipelines.rfp_intake.workers.base import MONTHLY_ORDERS, START_DATE, Datum, Finding, Worker, WorkerOutput

PROMPT = """\
Eres el analista de Last Mile and Carrier Management de TrackFlow. Lees los extractos de una solicitud de propuesta que afectan \
a los envíos para que el departamento pueda estimar el costo por envío, los transportistas disponibles según el destino y el SLA \
de entrega.

Busca estos datos. Los países donde está la empresa no son necesariamente los destinos de sus envíos.
- `monthly_orders`: pedidos o envíos al mes.
- `destinations`: a qué países, regiones o zonas hay que entregar.
- `package_profile`: peso, medidas o tipo de paquete.
- `delivery_time`: plazo o porcentaje de entregas a tiempo que exige.
- `carrier_requirements`: qué dice sobre transportistas (preferencias, exclusiones, si hay que elegirlos por él).
- `start_date`: cuándo quiere empezar. La fecha límite de la propuesta no es la de inicio.
- `carrier_rates_request`: solo si pide conocer las tarifas que TrackFlow tiene negociadas con transportistas concretos. Pedir el \
precio del servicio no es eso.\
"""


class LastMileOutput(WorkerOutput):
    monthly_orders: Finding | None
    destinations: Finding | None
    package_profile: Finding | None
    delivery_time: Finding | None
    carrier_requirements: Finding | None
    start_date: Finding | None
    carrier_rates_request: Finding | None


DATA = {
    MONTHLY_ORDERS: Datum("Envíos al mes", "¿Cuántos envíos al mes hay que entregar, de media y en temporada alta?"),
    "destinations": Datum("Destinos", "¿A qué países y zonas se entregan los pedidos, y en qué proporción?"),
    "package_profile": Datum("Tipo de paquete", "¿Qué peso y medidas tiene un paquete habitual?"),
    "delivery_time": Datum(
        "Plazo de entrega exigido", "¿Qué plazo de entrega y qué porcentaje de entregas a tiempo espera?"
    ),
    "carrier_requirements": Datum("Requisitos sobre transportistas"),
    START_DATE: Datum("Inicio de los envíos", "¿En qué fecha tienen que empezar los envíos?"),
    "carrier_rates_request": Datum("Petición de tarifas negociadas"),
}


def review(figures: dict[str, Figure], metadata: RfpMetadata) -> list[Alert]:
    """Las tarifas negociadas con cada transportista no se revelan: solo el costo final (CONTEXT §5)."""
    request = figures.get("carrier_rates_request")
    if request is None:
        return []
    return [
        Alert(
            rule="carrier-rates-confidential",
            message=(
                "El cliente pide las tarifas negociadas con transportistas. TrackFlow no las revela: solo el costo final que "
                "se le ofrece."
            ),
            evidence=request.evidence,
        )
    ]


WORKER = Worker("lastmile", PROMPT, LastMileOutput, DATA, review)
