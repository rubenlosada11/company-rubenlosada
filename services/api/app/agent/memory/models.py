"""Modelos de la memoria. Los que rellena el modelo de lenguaje son «candidatos»: no valen nada hasta pasar `policy.py`."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class MemoryCategory(StrEnum):
    """Lo único que se puede recordar: las tres clases de «Qué SÍ vale la pena recordar» de `CONTEXT-memory.es.md`."""

    CARRIER_RULE = "carrier_rule"
    INCIDENT_CONTEXT = "incident_context"
    CLIENT_REPORT_PREFERENCE = "client_report_preference"


class Carrier(StrEnum):
    UPS = "UPS"
    FEDEX = "FedEx"
    DHL = "DHL"
    MRW = "MRW"
    SEUR = "SEUR"
    LOCAL = "local"  # los transportistas locales no tienen nombre en el CONTEXT


class Country(StrEnum):
    US = "US"
    ES = "ES"


class Operation(StrEnum):
    CREATE = "create"
    UPDATE = "update"


class DecisionKind(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    EDIT = "EDIT"
    AMBIGUOUS = "AMBIGUOUS"
    UNRELATED = "UNRELATED"
    EXPIRED = "EXPIRED"  # no la toma nadie: la propuesta ha caducado sin respuesta


class ProposalStatus(StrEnum):
    PENDING = "pending"
    COMMITTED = "committed"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"  # el usuario la ha editado: la sustituye otra propuesta
    DISCARDED = "discarded"  # respuesta ambigua, cambio de tema o edición no permitida
    EXPIRED = "expired"
    CONFLICT = "conflict"  # el recuerdo cambió entre la propuesta y la aprobación


class AuditEvent(StrEnum):
    PROPOSED = "proposed"
    BLOCKED = "blocked"  # la política ha impedido proponerlo (sin el contenido)
    DECISION = "decision"
    WRITTEN = "memory_written"
    WRITE_FAILED = "write_failed"
    MEMORY_EXPIRED = "memory_expired"
    DUPLICATE_REMOVED = "duplicate_removed"
    DELETED = "memory_deleted"


class MemoryDraft(BaseModel):
    """Contenido ya validado por la política, listo para proponerse."""

    model_config = ConfigDict(frozen=True)

    operation: Operation
    category: MemoryCategory
    memory_key: str
    content: str
    justification: str
    # Fragmento literal del mensaje del usuario que lo origina. `None` si contenía algún dato que no se puede guardar.
    evidence: str | None
    target_memory_id: str | None = None
    target_version: int | None = None


class MemoryProposal(MemoryDraft):
    id: str
    user_id: str
    conversation_id: str
    # Ejecución del agente (trace) del mensaje que la originó.
    origin_trace_id: str
    # Propuesta de la que sale, si es una edición del usuario.
    parent_proposal_id: str | None = None
    # Huella del contenido normalizado: detecta propuestas repetidas.
    content_hash: str
    status: ProposalStatus
    created_at: datetime
    expires_at: datetime
    resolved_at: datetime | None = None


class MemoryDecision(BaseModel):
    """Decisión sobre una propuesta concreta. `user_id` sale del token de la petición, nunca del texto del mensaje."""

    model_config = ConfigDict(frozen=True)

    proposal_id: str
    user_id: str
    conversation_id: str
    trace_id: str
    kind: DecisionKind
    # Códigos que la explican, p. ej. lo que incumple una edición no permitida.
    reasons: list[str] = Field(default_factory=list)


class Memory(BaseModel):
    """Recuerdo aprobado. `memory_key` es único por usuario: no puede haber dos del mismo asunto."""

    model_config = ConfigDict(frozen=True)

    id: str
    user_id: str
    memory_key: str
    category: MemoryCategory
    content: str
    version: int
    source_proposal_id: str
    created_at: datetime
    approved_at: datetime
    expires_at: datetime


class CommitResult(BaseModel):
    """`committed` y `already_committed` son los únicos resultados con el recuerdo guardado y comprobado."""

    outcome: Literal["committed", "already_committed", "expired", "not_pending", "conflict", "failed"]
    memory: Memory | None = None


class PendingLookup(BaseModel):
    pending: MemoryProposal | None = None
    # La que estaba pendiente y se acaba de cerrar por caducidad.
    expired: MemoryProposal | None = None


class ConsolidationResult(BaseModel):
    expired_proposals: int = 0
    expired_memories: int = 0
    duplicates_removed: int = 0


class MemoryAuditEntry(BaseModel):
    """Una línea del registro, que solo admite inserciones."""

    id: int
    occurred_at: datetime
    event: AuditEvent
    user_id: str
    conversation_id: str | None = None
    trace_id: str | None = None
    proposal_id: str | None = None
    memory_id: str | None = None
    memory_version: int | None = None
    decision: DecisionKind | None = None
    proposed_content: str | None = None
    approved_content: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
