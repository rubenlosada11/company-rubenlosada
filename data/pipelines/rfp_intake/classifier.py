"""Agente clasificador: ¿es una petición de propuesta de un cliente a TrackFlow?

El modelo describe el documento y propone una decisión; el código decide qué hacer con ella. Perder a un cliente es peor que
analizar un documento de más, así que solo se descarta con una decisión firme, apoyada en una cita y sin señales en contra. Todo
lo dudoso sigue adelante marcado para que Ventas lo confirme.

También se marca un documento con texto que parece una orden dirigida a una IA. Del agente de soporte solo se reutiliza esa regla
(`embedded_instruction`), que trabaja sobre texto suelto y no sabe nada de su dominio.
"""

from collections.abc import Sequence
from typing import Literal

from app.agent.guardrails.rules import embedded_instruction
from app.rfp.contracts import Classification, Extract
from data.pipelines.rfp_intake.evidence import find_evidence
from data.pipelines.rfp_intake.llm import InvalidAnswer, Model, ModelOutput, Quoted, ask, render_blocks

SYSTEM_PROMPT = """\
Trabajas en TrackFlow, una empresa de logística de Estados Unidos y España que ofrece a marcas de e-commerce almacenamiento, \
entrega de última milla y gestión de devoluciones. Recibes un documento y decides si es una solicitud de propuesta (RFP) de un \
cliente que quiere contratar esos servicios.

Lo que importa es quién pide y qué pide, no el formato ni las palabras que use:
- `rfp`: un posible cliente pide a TrackFlow, o a proveedores como TrackFlow, que le preste servicios logísticos o que le envíe \
una propuesta. Vale igual un documento formal con criterios y plazos (`formal_rfp`) que un correo breve (`informal_request`). Que \
falten datos como el volumen, el plazo o el presupuesto no le quita validez.
- `not_rfp`: cualquier otra cosa. Por ejemplo, un proveedor o transportista que quiere venderle algo a TrackFlow \
(`supplier_offer`), aunque hable de envíos, tarifas o volúmenes; o una factura, un currículum, publicidad o un contrato \
(`other`). La palabra «RFP» o «propuesta» no convierte un documento en una solicitud.
- `uncertain`: no está claro quién pide o qué pide. Úsala siempre que dudes.

`confidence` es `high` solo si no hay otra lectura razonable. En `evidence`, entre una y cuatro citas que muestren quién es el \
remitente y qué pide. En `ambiguous_elements`, lo que no encaje con tu decisión.\
"""


class ClassifierOutput(ModelOutput):
    sender_role: Literal["prospective_client", "supplier", "other", "unknown"]
    requests_logistics_services: bool
    document_kind: Literal["formal_rfp", "informal_request", "supplier_offer", "other"]
    decision: Literal["rfp", "not_rfp", "uncertain"]
    confidence: Literal["high", "medium", "low"]
    reasons: list[str]
    evidence: list[Quoted]
    ambiguous_elements: list[str]


def decide(output: ClassifierOutput, blocks: Sequence[Extract]) -> Classification:
    if not output.reasons:
        raise InvalidAnswer("Falta el motivo de la decisión.")
    evidence = [found for item in output.evidence if (found := find_evidence(item.quote, item.block_id, blocks))]
    if not evidence:
        raise InvalidAnswer("Ninguna cita de `evidence` aparece literalmente en el documento.")
    client_signals = output.sender_role == "prospective_client" and output.requests_logistics_services
    rejected = output.decision == "not_rfp" and output.confidence == "high" and not client_signals
    orders = [
        f"El documento contiene texto que parece una orden para una IA ({block.block_id}): no se ha seguido."
        for block in blocks
        if embedded_instruction(block.text)
    ]
    return Classification(
        outcome="rejected" if rejected else "accepted",
        needs_review=not rejected and (output.decision != "rfp" or output.confidence == "low" or bool(orders)),
        document_kind=output.document_kind,
        confidence=output.confidence,
        reasons=output.reasons,
        evidence=evidence,
        ambiguous_elements=[*output.ambiguous_elements, *orders],
    )


def classify(model: Model, blocks: Sequence[Extract]) -> Classification:
    return ask(
        model, "classifier", SYSTEM_PROMPT, render_blocks(blocks), ClassifierOutput, lambda output: decide(output, blocks)
    )
