"""Agente synthesizer: consolida los análisis y responde qué tiene que pedir Ventas a cada departamento y a quién.

El modelo solo redacta el resumen y la petición a cada departamento. Todo lo demás (cifras, citas, contradicciones, preguntas,
avisos y responsables) lo junta el código a partir de los resultados guardados: no se puede perder ni cambiar al resumir.
"""

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from app.rfp.contracts import (
    Classification,
    Contradiction,
    DepartmentAnalysis,
    DepartmentBrief,
    DepartmentId,
    HandoffPayload,
    MissingInformation,
    RfpMetadata,
    RoutingPlan,
    SalesAction,
    Statement,
)
from data.pipelines.rfp_intake.departments import DEPARTMENTS, SERVICE_LABELS
from data.pipelines.rfp_intake.evidence import grounded, numbers
from data.pipelines.rfp_intake.llm import InvalidAnswer, Model, ModelOutput, ask, data_block
from data.pipelines.rfp_intake.workers.base import MONTHLY_ORDERS

SYSTEM_PROMPT = """\
Preparas el resultado del análisis de una solicitud de propuesta para el equipo de Ventas de TrackFlow. Recibes los datos ya \
extraídos y comprobados, no el documento.

- `executive_summary`: entre tres y seis frases para alguien que no va a leer el documento: quién es el cliente, qué pide y qué \
no, para cuándo, qué departamentos intervienen y qué falta por saber o se contradice.
- `department_requests`: una por cada departamento activo. Lo que Ventas tiene que pedirle para esta solicitud concreta: los datos \
de `que_aporta`, aplicados a lo que pide el cliente. Una o dos frases que empiezan por un verbo en infinitivo («Confirmar la \
capacidad para…», «Indicar el coste por…»). Aún no se redacta ninguna propuesta: no pidas prepararla. Lo que falta por saber se le \
pregunta al cliente, no al departamento. No incluyas el nombre del responsable.

No propongas precios, plazos ni compromisos de TrackFlow, y no escribas ninguna cifra que no esté en los datos. Solo hay \
contradicciones si aparecen en `contradicciones`: dilas sin elegir ninguna versión. Si la lista está vacía, no hables de ellas.\
"""

COUNTRIES = {"US": "Estados Unidos", "ES": "España"}
# La misma pregunta con otro nombre en los metadatos y en los departamentos.
_SAME_FIELD = {"monthly_volume": MONTHLY_ORDERS}


class DepartmentRequestOut(ModelOutput):
    department_id: DepartmentId
    request: str


class SynthesizerOutput(ModelOutput):
    executive_summary: str
    department_requests: list[DepartmentRequestOut]


def _key(item: Contradiction) -> frozenset[str]:
    """Lo que se contradice: las cifras o, si no las hay, los bloques de los que salen las afirmaciones."""
    figures = {number for statement in item.statements for number in numbers(statement.value)}
    return frozenset(figures or {statement.evidence.block_id for statement in item.statements})


def find_contradictions(
    metadata: RfpMetadata, analyses: Mapping[str, DepartmentAnalysis]
) -> list[Contradiction]:
    """Las que solo aparecen al comparar las cifras de cada departamento entre sí y con los metadatos, y las que ha visto alguno.

    La misma contradicción vista por varios se cuenta una vez.
    """
    statements: dict[str, list[tuple[float, str, Statement]]] = {}
    if volume := metadata.monthly_volume:
        statement = Statement(source="Metadatos", value=volume.text, evidence=volume.evidence)
        statements[MONTHLY_ORDERS] = [(volume.amount, "Pedidos al mes", statement)]
    for department_id, analysis in analyses.items():
        for figure in analysis.figures:
            if figure.amount is not None:
                source = DEPARTMENTS[department_id].name
                statement = Statement(source=source, value=figure.value, evidence=figure.evidence)
                statements.setdefault(figure.concept, []).append((figure.amount, figure.label, statement))
    found = [
        Contradiction(
            concept=concept,
            description=f"{items[0][1]}: el documento da cifras distintas según la parte que se lea.",
            statements=[statement for _, _, statement in items],
        )
        for concept, items in statements.items()
        if len({amount for amount, _, _ in items}) > 1
    ]
    found += [item for analysis in analyses.values() for item in analysis.contradictions]
    unique: dict[frozenset[str], Contradiction] = {}
    for item in found:
        unique.setdefault(_key(item), item)
    return list(unique.values())


def _missing(metadata: RfpMetadata, analyses: Mapping[str, DepartmentAnalysis]) -> list[MissingInformation]:
    """Una sola pregunta por dato, aunque la necesiten varios departamentos. Entonces no es de ninguno en concreto."""
    merged: dict[str, MissingInformation] = {}
    for item in (entry for analysis in analyses.values() for entry in analysis.missing_information):
        if item.field in merged:
            item = merged[item.field].model_copy(update={"department_id": None})
        merged[item.field] = item
    known = {figure.concept for analysis in analyses.values() for figure in analysis.figures}
    for item in metadata.missing_information:
        field = _SAME_FIELD.get(item.field, item.field)
        if field not in known:
            merged.setdefault(field, item)
    return list(merged.values())


def _facts(
    metadata: RfpMetadata,
    plan: RoutingPlan,
    analyses: Mapping[str, DepartmentAnalysis],
    missing: Sequence[MissingInformation],
    contradictions: Sequence[Contradiction],
) -> dict[str, Any]:
    def text(item: Any) -> str | None:
        return item.text if item else None

    volume, country = metadata.monthly_volume, metadata.client_country

    def figures(department_id: str) -> dict[str, str]:
        """Sin el volumen que ya va en `volumen_mensual`: escrito de dos formas, el modelo lo cuenta como dos cifras distintas."""
        return {
            item.label: item.value
            for item in analyses[department_id].figures
            if not (volume and item.concept == MONTHLY_ORDERS and numbers(item.value) == numbers(volume.text))
        }

    return {
        "cliente": text(metadata.client_name),
        "pais": COUNTRIES.get(country or "") or text(metadata.client_country_evidence),
        "servicios_pedidos": [SERVICE_LABELS[item.service] for item in metadata.services_requested],
        "servicios_que_no_necesita": [SERVICE_LABELS[item.service] for item in metadata.services_excluded],
        "volumen_mensual": volume.text if volume else None,
        "fecha_limite_propuesta": text(metadata.deadline),
        "inicio_del_servicio": text(metadata.service_start),
        "presupuesto": text(metadata.budget_range),
        "departamentos_activos": [
            {
                "department_id": item.department_id,
                "nombre": item.department,
                "que_aporta": DEPARTMENTS[item.department_id].contributes,
                "objetivo": item.objective,
                "requisitos": [requirement.text for requirement in item.requirements],
                "aspectos_clave": [aspect.text for aspect in analyses[item.department_id].key_aspects],
                "datos": figures(item.department_id),
                "falta": [entry.label for entry in analyses[item.department_id].missing_information],
                "avisos": [alert.message for alert in analyses[item.department_id].alerts],
            }
            for item in plan.workstreams
        ],
        "departamentos_que_no_intervienen": {item.department: item.reason for item in plan.inactive_departments},
        "necesidades_sin_departamento": [item.mention for item in plan.unassigned_needs],
        "falta_preguntar_al_cliente": [item.question for item in missing],
        "contradicciones": [
            {"descripcion": item.description, "afirmaciones": [statement.value for statement in item.statements]}
            for item in contradictions
        ],
    }


def _check(output: SynthesizerOutput, plan: RoutingPlan, facts: str) -> dict[str, str]:
    active = sorted(item.department_id for item in plan.workstreams)
    if sorted(item.department_id for item in output.department_requests) != active:
        raise InvalidAnswer(f"`department_requests` debe tener exactamente una petición para: {', '.join(active) or 'nadie'}.")
    texts = [output.executive_summary, *(item.request for item in output.department_requests)]
    if not all(text.strip() for text in texts):
        raise InvalidAnswer("Hay un texto vacío.")
    if not all(grounded(text, [facts]) for text in texts):
        raise InvalidAnswer("Has escrito una cifra que no está en los datos.")
    return {item.department_id: item.request.strip() for item in output.department_requests}


def _actions(payload: HandoffPayload) -> list[SalesAction]:
    client = payload.metadata.client_name.text if payload.metadata.client_name else "el cliente"
    actions = []
    if payload.classification.needs_review:
        doubts = " ".join(payload.classification.ambiguous_elements) or " ".join(payload.classification.reasons)
        actions.append(
            SalesAction(
                kind="confirm_classification",
                addressee=client,
                text=f"Confirma que es una solicitud de propuesta antes de trabajar en ella. {doubts}".strip(),
            )
        )
    actions += [
        SalesAction(
            kind="resolve_contradiction",
            addressee=client,
            text=f"{item.description} Pregunta cuál es el dato correcto: "
            + " / ".join(dict.fromkeys(statement.value for statement in item.statements)),
        )
        for item in payload.contradictions
    ]
    actions += [SalesAction(kind="review_alert", addressee=None, text=item.message) for item in payload.alerts]
    actions += [
        SalesAction(kind="request_department", addressee=item.owner, text=item.request, department_id=item.department_id)
        for item in payload.departments
    ]
    actions += [
        SalesAction(kind="ask_client", addressee=client, text=item.question, department_id=item.department_id)
        for item in payload.missing_information
    ]
    actions += [
        SalesAction(
            kind="assign_need",
            addressee=None,
            text=(
                f"«{item.mention}» no lo cubre ningún departamento de la propuesta. Decide quién lo atiende en TrackFlow o "
                "acláralo con el cliente antes de ofertar."
            ),
        )
        for item in payload.unassigned_needs
    ]
    return actions


def synthesize(
    model: Model,
    *,
    ticket_id: str,
    rfp_id: str,
    classification: Classification,
    metadata: RfpMetadata,
    plan: RoutingPlan,
    analyses: Mapping[str, DepartmentAnalysis],
    section_ids: Mapping[str, str],
) -> HandoffPayload:
    missing = _missing(metadata, analyses)
    contradictions = find_contradictions(metadata, analyses)
    facts = json.dumps(_facts(metadata, plan, analyses, missing, contradictions), ensure_ascii=False, indent=1)

    def build(output: SynthesizerOutput) -> HandoffPayload:
        requests = _check(output, plan, facts)
        payload = HandoffPayload(
            ticket_id=ticket_id,
            rfp_id=rfp_id,
            generated_at=datetime.now(UTC),
            executive_summary=output.executive_summary.strip(),
            classification=classification,
            metadata=metadata,
            departments=[
                DepartmentBrief(
                    department_id=item.department_id,
                    department=item.department,
                    owner=item.owner,
                    request=requests[item.department_id],
                    workstream=item,
                    analysis=analyses[item.department_id],
                    section_id=section_ids[item.department_id],
                )
                for item in plan.workstreams
            ],
            inactive_departments=plan.inactive_departments,
            unassigned_needs=plan.unassigned_needs,
            missing_information=missing,
            contradictions=contradictions,
            alerts=[*plan.alerts, *(alert for analysis in analyses.values() for alert in analysis.alerts)],
            sales_actions=[],
        )
        return payload.model_copy(update={"sales_actions": _actions(payload)})

    return ask(model, "synthesizer", SYSTEM_PROMPT, data_block("datos", facts), SynthesizerOutput, build)
