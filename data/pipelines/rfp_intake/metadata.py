"""Agente de metadatos: los campos del CONTEXT (§2.3), cada uno con su cita.

La moneda no se le pregunta al modelo: sale del país del cliente (CONTEXT §5). Un campo que falta se convierte en una pregunta
para el cliente.
"""

from collections.abc import Sequence
from datetime import date

from app.rfp.contracts import (
    Country,
    DatedText,
    Evidence,
    Extract,
    MissingInformation,
    MonthlyVolume,
    RequestedService,
    RfpMetadata,
    Service,
    SourcedText,
)
from data.pipelines.rfp_intake.evidence import amount_in, find_evidence, numbers
from data.pipelines.rfp_intake.llm import InvalidAnswer, Model, ModelOutput, Quoted, ask, render_blocks

CURRENCIES = {"US": "USD", "ES": "EUR"}
MONTHS = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)  # fmt: skip

SYSTEM_PROMPT = """\
Extraes los metadatos de una solicitud de propuesta que un posible cliente envía a TrackFlow, una empresa de logística.

- `client_name`: la empresa que pide el servicio.
- `client_country`: el país del cliente, no los países a los que vende. `US` (Estados Unidos), `ES` (España) u `other`; en `text`, \
el país o lugar como aparece en el documento. `null` si el documento no lo dice.
- `services_requested`: los servicios que pide. `warehousing` (almacenamiento, preparación de pedidos), `last_mile` (envío al \
destinatario final, gestión o elección de transportistas) y `reverse_logistics` (devoluciones).
- `services_excluded`: los que dice expresamente que no necesita.
- `monthly_volume`: pedidos o envíos **al mes**. Un número de SKUs, de referencias o una cifra anual no es un volumen mensual: en \
ese caso, `null`. `amount` es la cifra tal como está escrita.
- `proposal_deadline`: fecha límite para entregar la propuesta. `iso_date` (AAAA-MM-DD) solo si el documento da día, mes y año.
- `service_start`: cuándo quiere empezar a usar el servicio. No es la fecha límite de la propuesta. Mismo criterio de fechas.
- `budget`: presupuesto de referencia.\
"""

QUESTIONS = {
    "client_name": ("Nombre del cliente", "¿Cuál es el nombre legal de la empresa que solicita la propuesta?"),
    "client_country": (
        "País del cliente",
        "¿En qué país está la empresa? De ello depende la moneda de la propuesta: USD en Estados Unidos y EUR en España.",
    ),
    "services_requested": ("Servicios solicitados", "¿Qué servicios necesita: almacenamiento, última milla, devoluciones?"),
    "monthly_volume": ("Volumen mensual", "¿Cuántos pedidos al mes gestiona, de media y en temporada alta?"),
    "deadline": ("Fecha límite de la propuesta", "¿Para qué fecha necesita recibir la propuesta?"),
    "budget_range": ("Presupuesto de referencia", "¿Tiene un presupuesto de referencia?"),
}


class TextOut(Quoted):
    text: str


class CountryOut(Quoted):
    country: Country
    text: str


class ServiceOut(Quoted):
    service: Service


class VolumeOut(Quoted):
    amount: int
    unit: str


class DateOut(Quoted):
    text: str
    iso_date: str | None


class MetadataOutput(ModelOutput):
    client_name: TextOut | None
    client_country: CountryOut | None
    services_requested: list[ServiceOut]
    services_excluded: list[ServiceOut]
    monthly_volume: VolumeOut | None
    proposal_deadline: DateOut | None
    service_start: DateOut | None
    budget: TextOut | None


def _full_date(item: DateOut, evidence: Evidence) -> date | None:
    """La fecha, solo si el día y el año están escritos en la cita."""
    try:
        value = date.fromisoformat(item.iso_date or "")
    except ValueError:
        return None
    return value if {str(value.day), str(value.year)} <= numbers(evidence.quote) else None


def _wording(text: str, evidence: Evidence, value: date | None = None) -> str:
    """El texto del modelo, si conserva la fecha o la cifra de la cita. A veces devuelve el nombre del campo («Fecha límite de la
    propuesta»), y ese texto es el que se ve en pantalla y el que leen los demás agentes."""
    written = numbers(text)
    if value:
        complete = {str(value.day), str(value.year)} <= written
        return text if complete else f"{value.day} de {MONTHS[value.month - 1]} de {value.year}"
    return text if not numbers(evidence.quote) or written & numbers(evidence.quote) else evidence.quote


def build(output: MetadataOutput, blocks: Sequence[Extract]) -> RfpMetadata:
    def locate(item: Quoted | None, field: str) -> Evidence | None:
        if item is None:
            return None
        found = find_evidence(item.quote, item.block_id, blocks)
        if found is None:
            raise InvalidAnswer(f"La cita de `{field}` no aparece literalmente en el documento.")
        return found

    def text(item: TextOut | None, field: str) -> SourcedText | None:
        found = locate(item, field)
        return SourcedText(text=item.text.strip(), evidence=found) if found else None

    def moment(item: DateOut | None, field: str) -> DatedText | None:
        found = locate(item, field)
        if not found:
            return None
        value = _full_date(item, found)
        return DatedText(text=_wording(item.text.strip(), found, value), value=value, evidence=found)

    def services(items: list[ServiceOut], field: str) -> list[RequestedService]:
        unique = {item.service: item for item in reversed(items)}
        return [
            RequestedService(service=service, evidence=locate(unique[service], field))
            for service in ("warehousing", "last_mile", "reverse_logistics")
            if service in unique
        ]

    requested = services(output.services_requested, "services_requested")
    excluded = services(output.services_excluded, "services_excluded")
    if both := {item.service for item in requested} & {item.service for item in excluded}:
        raise InvalidAnswer(f"Un servicio no puede estar pedido y excluido a la vez: {', '.join(sorted(both))}.")

    volume = None
    if output.monthly_volume is not None:
        found = locate(output.monthly_volume, "monthly_volume")
        if output.monthly_volume.amount <= 0 or not amount_in(output.monthly_volume.amount, found.quote):
            raise InvalidAnswer("La cifra de `monthly_volume` no está en su cita.")
        volume = MonthlyVolume(amount=output.monthly_volume.amount, unit=output.monthly_volume.unit, evidence=found)

    budget = text(output.budget, "budget")
    if budget:
        budget = budget.model_copy(update={"text": _wording(budget.text, budget.evidence)})

    country = output.client_country
    country_evidence = locate(country, "client_country")
    fields = {
        "client_name": text(output.client_name, "client_name"),
        "client_country": country.country if country else None,
        "services_requested": requested,
        "monthly_volume": volume,
        "deadline": moment(output.proposal_deadline, "proposal_deadline"),
        "budget_range": budget,
    }
    return RfpMetadata(
        **fields,
        client_country_evidence=(
            SourcedText(text=country.text.strip(), evidence=country_evidence) if country_evidence else None
        ),
        currency=CURRENCIES.get(fields["client_country"] or ""),
        services_excluded=excluded,
        service_start=moment(output.service_start, "service_start"),
        missing_information=[
            MissingInformation(field=field, label=label, question=question)
            for field, (label, question) in QUESTIONS.items()
            if not fields[field]
        ],
    )


def extract_metadata(model: Model, blocks: Sequence[Extract]) -> RfpMetadata:
    return ask(
        model, "metadata", SYSTEM_PROMPT, render_blocks(blocks), MetadataOutput, lambda output: build(output, blocks)
    )
