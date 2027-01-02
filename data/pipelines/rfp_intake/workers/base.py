"""Mecánica común de los agentes de departamento.

Cada agente rellena una ficha con campos propios. Un campo vacío no se inventa: si el departamento lo necesita (`question`), se
convierte en una pregunta para el cliente.
"""

from collections.abc import Callable
from dataclasses import dataclass

from app.rfp.contracts import (
    Alert,
    Contradiction,
    DepartmentAnalysis,
    DepartmentId,
    Figure,
    KeyAspect,
    MissingInformation,
    RfpMetadata,
    Statement,
    Workstream,
)
from data.pipelines.rfp_intake.departments import DEPARTMENTS
from data.pipelines.rfp_intake.evidence import amount_in, find_evidence, grounded, unverified_alert
from data.pipelines.rfp_intake.llm import InvalidAnswer, Model, ModelOutput, Quoted, ask, data_block, render_blocks

# Mismo nombre en todos los departamentos que usan el dato: así se pueden comparar sus cifras (`synthesizer.py`).
MONTHLY_ORDERS = "monthly_orders"
START_DATE = "start_date"


class Finding(Quoted):
    """Un dato del documento. `amount` y `unit`, solo si es una cantidad, con la cifra tal como está escrita."""

    value: str
    amount: float | None
    unit: str | None


class AspectOut(Quoted):
    text: str


class StatementOut(Quoted):
    value: str


class ContradictionOut(ModelOutput):
    description: str
    statements: list[StatementOut]


class WorkerOutput(ModelOutput):
    """Lo que devuelve cualquier agente. Cada departamento añade sus campos, todos `Finding | None`."""

    key_aspects: list[AspectOut]
    contradictions: list[ContradictionOut]


@dataclass(frozen=True)
class Datum:
    """Un campo de la ficha. `question`: qué preguntar al cliente si no está; `None` si no hace falta."""

    label: str
    question: str | None = None


# Recibe lo encontrado y los metadatos, y devuelve los avisos propios del departamento.
Review = Callable[[dict[str, Figure], RfpMetadata], list[Alert]]


@dataclass(frozen=True)
class Worker:
    department_id: DepartmentId
    prompt: str
    schema: type[WorkerOutput]
    data: dict[str, Datum]
    review: Review


COMMON_PROMPT = """\
- `key_aspects`: entre uno y seis aspectos que el departamento tiene que conocer para preparar su parte, cada uno con su cita. \
Concretos y fieles: incluye las condiciones y los límites que pone el cliente.
- `contradictions`: afirmaciones del documento que no pueden ser ciertas a la vez, con una cita de cada una. No elijas cuál vale. \
Casi siempre es una lista vacía: que falte un dato no es una contradicción.
- No propongas precios, plazos, capacidades ni compromisos de TrackFlow: eso lo hará el departamento.\
"""


def _context(workstream: Workstream, metadata: RfpMetadata) -> str:
    """Encargo y metadatos compartidos. Del documento, solo los extractos de este departamento."""
    volume = metadata.monthly_volume
    shared = [
        f"Cliente: {metadata.client_name.text if metadata.client_name else 'no consta'}",
        f"País: {metadata.client_country_evidence.text if metadata.client_country_evidence else 'no consta'}",
        f"Volumen mensual: {volume.text if volume else 'no consta'}",
        f"Inicio del servicio: {metadata.service_start.text if metadata.service_start else 'no consta'}",
        f"Fecha límite de la propuesta: {metadata.deadline.text if metadata.deadline else 'no consta'}",
    ]
    needed = "\n".join(f"- {item}" for item in workstream.data_needed) or "- (sin detalle)"
    brief = f"Objetivo: {workstream.objective}\nDatos que hay que buscar:\n{needed}"
    return "\n\n".join(
        [data_block("encargo", brief), data_block("metadatos", "\n".join(shared)), render_blocks(workstream.extracts)]
    )


def _shared_figure(name: str, label: str, metadata: RfpMetadata) -> Figure | None:
    """Un dato que el departamento necesita y que ya está en los metadatos, aunque no salga en sus extractos."""
    volume, start = metadata.monthly_volume, metadata.service_start
    if name == MONTHLY_ORDERS and volume:
        return Figure(
            concept=name,
            label=label,
            value=volume.text,
            amount=volume.amount,
            unit=volume.unit,
            evidence=volume.evidence,
        )
    if name == START_DATE and start:
        return Figure(concept=name, label=label, value=start.text, evidence=start.evidence)
    return None


def _build(output: WorkerOutput, worker: Worker, workstream: Workstream, metadata: RfpMetadata) -> DepartmentAnalysis:
    extracts = workstream.extracts
    sources = [extract.text for extract in extracts]
    unverified = 0

    figures: dict[str, Figure] = {}
    for name, datum in worker.data.items():
        finding: Finding | None = getattr(output, name)
        evidence = find_evidence(finding.quote, finding.block_id, extracts) if finding else None
        if finding and evidence and (finding.amount is None or amount_in(finding.amount, evidence.quote)):
            if grounded(finding.value, [evidence.quote]):
                figures[name] = Figure(
                    concept=name,
                    label=datum.label,
                    value=finding.value,
                    amount=finding.amount,
                    unit=finding.unit,
                    evidence=evidence,
                )
                continue
        unverified += finding is not None
        if shared := _shared_figure(name, datum.label, metadata):
            figures[name] = shared

    aspects = []
    for item in output.key_aspects:
        evidence = find_evidence(item.quote, item.block_id, extracts)
        if evidence and grounded(item.text, sources):
            aspects.append(KeyAspect(text=item.text, evidence=evidence))
        else:
            unverified += 1
    if not aspects:
        raise InvalidAnswer("Ningún aspecto clave tiene una cita literal del documento.")

    department = DEPARTMENTS[worker.department_id].name
    contradictions = []
    for item in output.contradictions:
        statements = [
            Statement(source=department, value=statement.value, evidence=evidence)
            for statement in item.statements
            if (evidence := find_evidence(statement.quote, statement.block_id, extracts))
        ]
        if len(statements) > 1:
            contradictions.append(
                Contradiction(concept="document", description=item.description, statements=statements)
            )
        else:
            unverified += 1

    alerts = worker.review(figures, metadata)
    if unverified:
        alerts = [*alerts, unverified_alert(unverified, department)]
    return DepartmentAnalysis(
        department_id=worker.department_id,
        key_aspects=aspects,
        figures=list(figures.values()),
        missing_information=[
            MissingInformation(field=name, label=datum.label, question=datum.question, department_id=worker.department_id)
            for name, datum in worker.data.items()
            if datum.question and name not in figures
        ],
        contradictions=contradictions,
        alerts=alerts,
    )


def analyze(model: Model, worker: Worker, workstream: Workstream, metadata: RfpMetadata) -> DepartmentAnalysis:
    return ask(
        model,
        worker.department_id,
        f"{worker.prompt}\n\n{COMMON_PROMPT}",
        _context(workstream, metadata),
        worker.schema,
        lambda output: _build(output, worker, workstream, metadata),
    )
