"""Agente orquestador: qué departamentos tienen que intervenir y qué partes del documento lee cada uno.

Solo activa los que el alcance necesita. Lo que el cliente pide y ninguno de los tres cubre queda como necesidad sin asignar,
con la mención original: el código no le pone responsable y Ventas decide quién la atiende.
"""

from collections.abc import Sequence

from app.rfp.contracts import (
    Alert,
    DepartmentId,
    Extract,
    InactiveDepartment,
    Requirement,
    RfpMetadata,
    RoutingPlan,
    UnassignedNeed,
    Workstream,
)
from data.pipelines.rfp_intake.departments import DEPARTMENTS, SERVICE_LABELS, describe
from data.pipelines.rfp_intake.evidence import find_evidence, unverified_alert
from data.pipelines.rfp_intake.llm import InvalidAnswer, Model, ModelOutput, Quoted, ask, render_blocks

SYSTEM_PROMPT = f"""\
Repartes el análisis de una solicitud de propuesta entre los departamentos de TrackFlow. Solo hay tres que participen:
{describe()}

Cada departamento debe aparecer exactamente una vez, en `workstreams` si tiene que intervenir o en `inactive_departments` si no.

- `workstreams`: solo los que hacen falta para lo que pide el cliente. Si el cliente dice que no necesita un servicio, o no lo \
pide, su departamento no interviene. Que una tarea sea habitual en logística no basta.
  - `objective`: qué tiene que averiguar o preparar ese departamento para esta solicitud, en una frase.
  - `requirements`: lo que el cliente exige o pide en su área.
  - `data_needed`: qué datos necesita de la solicitud para preparar su parte. `missing_information`: cuáles de ellos no están.
  - `block_ids`: los bloques que tiene que leer, todos los que le afecten y ninguno más. Incluye los de plazos, volumen y \
criterios de evaluación si tratan de su área.
- `inactive_departments`: con el motivo y, si el documento lo dice expresamente, la cita (`quote`); si no, `null`.
- `unassigned_needs`: lo que el cliente pide y queda fuera de lo que aportan los tres departamentos, como una integración de \
sistemas, aduanas o un área que TrackFlow no tiene. No lo repartas a la fuerza ni lo omitas. `mention` es la petición con sus \
palabras. No incluyas aquí el precio, los plazos ni los trámites de la propia solicitud.\
"""


class RequirementOut(Quoted):
    text: str


class WorkstreamOut(ModelOutput):
    department_id: DepartmentId
    objective: str
    requirements: list[RequirementOut]
    data_needed: list[str]
    missing_information: list[str]
    block_ids: list[str]


class InactiveOut(ModelOutput):
    department_id: DepartmentId
    reason: str
    quote: str | None


class UnassignedOut(Quoted):
    mention: str
    reason: str


class OrchestratorOutput(ModelOutput):
    workstreams: list[WorkstreamOut]
    inactive_departments: list[InactiveOut]
    unassigned_needs: list[UnassignedOut]


def _scope_alerts(plan_ids: set[str], metadata: RfpMetadata) -> list[Alert]:
    """Contraste entre dos agentes: los servicios de los metadatos y los departamentos activados."""
    requested = {item.service: item for item in metadata.services_requested}
    excluded = {item.service: item for item in metadata.services_excluded}
    alerts = []
    for department in DEPARTMENTS.values():
        label = SERVICE_LABELS[department.service]
        active = department.department_id in plan_ids
        if active and department.service in excluded:
            message = f"{department.name} participa, pero el cliente dice que no necesita {label}. Confírmalo con el cliente."
            alerts.append(Alert(rule="scope_mismatch", message=message, evidence=excluded[department.service].evidence))
        elif not active and department.service in requested:
            message = f"El cliente menciona {label}, pero {department.name} no participa en el análisis. Revisa si debe hacerlo."
            alerts.append(Alert(rule="scope_mismatch", message=message, evidence=requested[department.service].evidence))
    return alerts


def build(output: OrchestratorOutput, blocks: Sequence[Extract], metadata: RfpMetadata) -> RoutingPlan:
    listed = [item.department_id for item in (*output.workstreams, *output.inactive_departments)]
    if sorted(listed) != sorted(DEPARTMENTS):
        raise InvalidAnswer("Cada departamento debe aparecer exactamente una vez, activo o inactivo.")
    by_id = {block.block_id: block for block in blocks}
    workstreams, unverified = [], 0
    for item in sorted(output.workstreams, key=lambda item: list(DEPARTMENTS).index(item.department_id)):
        requirements = []
        for requirement in item.requirements:
            if evidence := find_evidence(requirement.quote, requirement.block_id, blocks):
                requirements.append(Requirement(text=requirement.text, evidence=evidence))
            else:
                unverified += 1
        # Los bloques de sus requisitos, siempre: el departamento tiene que poder leer lo que se le exige.
        wanted = {*item.block_ids, *(requirement.evidence.block_id for requirement in requirements)}
        extracts = [block for block_id, block in by_id.items() if block_id in wanted]
        if not requirements:
            raise InvalidAnswer(
                f"`{item.department_id}` está activo sin ningún requisito con una cita literal. Si el cliente no pide nada "
                "de su área, va en `inactive_departments`."
            )
        department = DEPARTMENTS[item.department_id]
        workstreams.append(
            Workstream(
                department_id=item.department_id,
                department=department.name,
                owner=department.owner,
                objective=item.objective,
                requirements=requirements,
                data_needed=item.data_needed,
                missing_information=item.missing_information,
                extracts=extracts,
            )
        )
    unassigned = []
    for need in output.unassigned_needs:
        if evidence := find_evidence(need.quote, need.block_id, blocks):
            unassigned.append(UnassignedNeed(mention=need.mention, reason=need.reason, evidence=evidence))
        else:
            unverified += 1
    alerts = _scope_alerts({item.department_id for item in workstreams}, metadata)
    if unverified:
        alerts.append(unverified_alert(unverified, "Reparto"))
    return RoutingPlan(
        workstreams=workstreams,
        inactive_departments=[
            InactiveDepartment(
                department_id=item.department_id,
                department=DEPARTMENTS[item.department_id].name,
                reason=item.reason,
                evidence=find_evidence(item.quote, None, blocks),
            )
            for item in output.inactive_departments
        ],
        unassigned_needs=unassigned,
        alerts=alerts,
    )


def orchestrate(model: Model, blocks: Sequence[Extract], metadata: RfpMetadata) -> RoutingPlan:
    return ask(
        model,
        "orchestrator",
        SYSTEM_PROMPT,
        render_blocks(blocks),
        OrchestratorOutput,
        lambda output: build(output, blocks, metadata),
    )
