"""Respuestas de `/api/rfps`. No incluyen rutas de ficheros, huellas, el identificador de la tarea ni quién subió el PDF."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.rfp import store
from app.rfp.contracts import Classification, DepartmentId, DocumentConversion, HandoffPayload
from app.rfp.failures import MESSAGES
from app.rfp.store import TicketRecord
from app.rfp.tables import FAILED, SECTION_COMPLETED, SECTION_FAILED, SUCCEEDED

TicketStatus = Literal["analizando", "descartado", "analisis_completo"]
ProcessingState = Literal["queued", "running", "retrying", "succeeded", "failed"]
StepState = Literal["done", "current", "pending", "failed", "skipped"]


class RfpAccepted(BaseModel):
    ticket_id: uuid.UUID
    status: TicketStatus


class Processing(BaseModel):
    """Cómo va la ejecución, aparte del estado del ticket."""

    state: ProcessingState
    error_code: str | None
    error_message: str | None
    stalled: bool = Field(description="Lleva demasiado tiempo sin avanzar: el proceso que lo analiza puede estar parado.")
    can_retry: bool


class ClassificationSummary(BaseModel):
    outcome: Literal["accepted", "rejected"]
    confidence: Literal["low", "medium", "high"]
    needs_review: bool


class RfpTicketSummary(BaseModel):
    ticket_id: uuid.UUID
    rfp_id: uuid.UUID | None
    filename: str
    client_name: str | None
    status: TicketStatus
    processing: Processing
    classification: ClassificationSummary | None
    departments_needed: list[DepartmentId] | None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None


class RfpTicketList(BaseModel):
    items: list[RfpTicketSummary]
    total: int
    limit: int
    offset: int


class Step(BaseModel):
    """Un paso del análisis. `done` significa que su resultado está guardado, no que haya pasado cierto tiempo."""

    id: Literal["received", "document", "classification", "metadata", "routing", "departments", "synthesis"]
    state: StepState


class DepartmentProgress(BaseModel):
    department_id: DepartmentId
    owner: str
    status: Literal["pending", "completed", "failed"]
    error_message: str | None


class RfpTicketDetail(RfpTicketSummary):
    size_bytes: int
    steps: list[Step]
    departments: list[DepartmentProgress]
    document: DocumentConversion | None
    classification: Classification | None
    discard_reason: str | None
    result: HandoffPayload | None


def _common(record: TicketRecord) -> dict[str, object]:
    ticket, metadata = record.ticket, record.metadata
    return {
        "ticket_id": ticket.ticket_id,
        "rfp_id": ticket.rfp_id,
        "filename": ticket.original_filename,
        "client_name": metadata.client_name if metadata else None,
        "status": ticket.status,
        "processing": Processing(
            state=ticket.processing_state,
            error_code=ticket.error_code,
            error_message=ticket.error_message,
            stalled=store.is_stalled(ticket),
            can_retry=store.can_retry(ticket),
        ),
        "departments_needed": metadata.departments_needed if metadata else None,
        "created_at": store.as_utc(ticket.created_at),
        "updated_at": store.as_utc(ticket.updated_at),
        "finished_at": store.as_utc(ticket.finished_at) if ticket.finished_at else None,
    }


def _steps(record: TicketRecord) -> list[Step]:
    """Cada paso se da por hecho solo si su resultado está en la base de datos."""
    ticket, sections = record.ticket, record.sections
    saved = {
        "received": True,
        "document": ticket.conversion is not None,
        "classification": ticket.classification is not None,
        "metadata": record.metadata is not None,
        "routing": ticket.routing_plan is not None,
        "departments": ticket.routing_plan is not None and all(item.status == SECTION_COMPLETED for item in sections),
        "synthesis": record.handoff is not None,
    }
    steps, pending = [], {SUCCEEDED: "skipped", FAILED: "failed"}.get(ticket.processing_state, "current")
    for name, done in saved.items():
        steps.append(Step(id=name, state="done" if done else pending))
        # Solo el primer paso sin hacer está en curso o ha fallado; los siguientes esperan.
        if not done and pending != "skipped":
            pending = "pending"
    return steps


def ticket_summary(record: TicketRecord) -> RfpTicketSummary:
    classification = record.ticket.classification
    return RfpTicketSummary(
        **_common(record),
        classification=ClassificationSummary.model_validate(classification) if classification else None,
    )


def ticket_detail(record: TicketRecord) -> RfpTicketDetail:
    ticket = record.ticket
    return RfpTicketDetail(
        **_common(record),
        size_bytes=ticket.pdf_bytes,
        steps=_steps(record),
        departments=[
            DepartmentProgress(
                department_id=item.department_id,
                owner=item.owner,
                status=item.status,
                error_message=MESSAGES[item.error_code] if item.status == SECTION_FAILED else None,
            )
            for item in record.sections
        ],
        document=ticket.conversion,
        classification=ticket.classification,
        discard_reason=ticket.discard_reason,
        result=record.handoff.payload if record.handoff else None,
    )
