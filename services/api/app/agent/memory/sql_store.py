"""Memoria clave-valor en la base de `DATABASE_URL`, como los traces: una fila por usuario y asunto (`memory_key`).

Tres tablas propias, sin relación con las colecciones del RAG:

- `agent_memory`: los recuerdos vigentes. Única por `(user_id, memory_key)`.
- `agent_memory_proposals`: las propuestas. Un índice único parcial impide dos pendientes en la misma conversación.
- `agent_memory_audit`: el registro. Solo admite inserciones: unos *triggers* rechazan modificarlo o borrarlo.

Guardar un recuerdo, cerrar su propuesta y dejar constancia es **una transacción**: o queda todo o no queda nada.

- **PostgreSQL / Supabase**: las crea `migrations/20270101120000_agent_memory.sql`. La API nunca las crea ni las altera.
- **SQLite** (sin `DATABASE_URL`, desarrollo local y tests): se crean equivalentes al primer uso.
"""

import logging
import threading
import uuid
import weakref
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    DDL,
    JSON,
    BigInteger,
    Column,
    Connection,
    DateTime,
    Engine,
    Identity,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    delete,
    event,
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.agent.memory.models import (
    AuditEvent,
    CommitResult,
    ConsolidationResult,
    DecisionKind,
    Memory,
    MemoryAuditEntry,
    MemoryCategory,
    MemoryDecision,
    MemoryDraft,
    MemoryProposal,
    Operation,
    PendingLookup,
    ProposalStatus,
)
from app.agent.memory.policy import (
    MAX_MEMORIES_PER_USER,
    PROPOSAL_TTL,
    REJECTION_COOLDOWN,
    expiry,
    find_violations,
)
from app.agent.memory.store import MemoryFull, MemoryStorageError, MemoryStore, PendingProposalExists
from app.agent.memory.text import fingerprint, repeats
from app.database import get_engine

logger = logging.getLogger("trackflow.agent")

MIGRATION_FILE = "migrations/20270101120000_agent_memory.sql"

# `MetaData` propio: el `create_all` del inventario no debe crearlas en PostgreSQL sin la seguridad de la migración.
metadata = MetaData()

_json = JSON().with_variant(JSONB(), "postgresql")
_timestamp = DateTime(timezone=True)

memories = Table(
    "agent_memory",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("memory_key", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("content", Text, nullable=False),
    Column("version", Integer, nullable=False),
    # La propuesta aprobada de la que sale esta versión. Única: una autorización no puede escribir dos veces.
    Column("source_proposal_id", Uuid, nullable=False, unique=True),
    Column("created_at", _timestamp, nullable=False),
    Column("approved_at", _timestamp, nullable=False),
    Column("expires_at", _timestamp, nullable=False),
    UniqueConstraint("user_id", "memory_key", name="agent_memory_user_key"),
)

proposals = Table(
    "agent_memory_proposals",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("conversation_id", Uuid, nullable=False),
    Column("origin_trace_id", Uuid, nullable=False),
    Column("parent_proposal_id", Uuid),
    Column("operation", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("memory_key", Text, nullable=False),
    Column("content", Text, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("justification", Text, nullable=False),
    Column("evidence", Text),
    Column("target_memory_id", Uuid),
    Column("target_version", Integer),
    Column("status", Text, nullable=False),
    Column("created_at", _timestamp, nullable=False),
    Column("expires_at", _timestamp, nullable=False),
    Column("resolved_at", _timestamp),
    Index(
        "agent_memory_proposals_one_pending",
        "user_id",
        "conversation_id",
        unique=True,
        sqlite_where=text("status = 'pending'"),
        postgresql_where=text("status = 'pending'"),
    ),
    Index("agent_memory_proposals_key_idx", "user_id", "memory_key"),
)

audit = Table(
    "agent_memory_audit",
    metadata,
    Column("id", BigInteger().with_variant(Integer, "sqlite"), Identity(always=True), primary_key=True),
    Column("occurred_at", _timestamp, nullable=False),
    Column("event", Text, nullable=False),
    Column("user_id", Text, nullable=False),
    Column("conversation_id", Uuid),
    Column("trace_id", Uuid),
    Column("proposal_id", Uuid),
    Column("memory_id", Uuid),
    Column("memory_version", Integer),
    Column("decision", Text),
    Column("proposed_content", Text),
    Column("approved_content", Text),
    Column("detail", _json, nullable=False),
    Index("agent_memory_audit_user_idx", "user_id", "id"),
)

# El equivalente en SQLite de los triggers de la migración.
for _operation in ("UPDATE", "DELETE"):
    event.listen(
        audit,
        "after_create",
        DDL(
            f"CREATE TRIGGER agent_memory_audit_no_{_operation.lower()} BEFORE {_operation} ON agent_memory_audit "
            "BEGIN SELECT RAISE(ABORT, 'agent_memory_audit es de solo inserción'); END"
        ).execute_if(dialect="sqlite"),
    )

_sqlite_lock = threading.Lock()
_sqlite_ready: "weakref.WeakSet[Engine]" = weakref.WeakSet()

_STATUS_AFTER: dict[DecisionKind, ProposalStatus] = {
    DecisionKind.REJECT: ProposalStatus.REJECTED,
    DecisionKind.EDIT: ProposalStatus.SUPERSEDED,
    DecisionKind.AMBIGUOUS: ProposalStatus.DISCARDED,
    DecisionKind.UNRELATED: ProposalStatus.DISCARDED,
}


class _Conflict(Exception):
    """El recuerdo ya no es el que era cuando se propuso el cambio."""


def _engine() -> Engine:
    engine = get_engine()
    if engine.dialect.name == "sqlite":
        # El candado evita que dos peticiones simultáneas intenten crear las tablas a la vez.
        with _sqlite_lock:
            if engine not in _sqlite_ready:
                metadata.create_all(engine)
                _sqlite_ready.add(engine)
    return engine


@contextmanager
def _transaction() -> Iterator[Connection]:
    try:
        with _engine().begin() as connection:
            yield connection
    except SQLAlchemyError as error:
        # Solo el tipo: el mensaje del controlador repite los valores de la consulta.
        cause = getattr(error, "orig", None) or error
        sqlstate = getattr(cause, "sqlstate", None)
        raise MemoryStorageError(type(cause).__name__ + (f" (SQLSTATE {sqlstate})" if sqlstate else "")) from None


def _utc(value: datetime | None) -> datetime | None:
    """SQLite devuelve las fechas sin zona; siempre se guardan en UTC."""
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def _plain_values(row: Mapping[str, Any]) -> dict[str, Any]:
    values = {}
    for name, value in row.items():
        if isinstance(value, uuid.UUID):
            value = str(value)
        elif isinstance(value, datetime):
            value = _utc(value)
        values[name] = value
    return values


def _memory(row: Any) -> Memory:
    return Memory.model_validate(_plain_values(row._mapping))


def _proposal(row: Any) -> MemoryProposal:
    return MemoryProposal.model_validate(_plain_values(row._mapping))


def _as_uuid(value: str | None) -> uuid.UUID | None:
    return uuid.UUID(value) if value is not None else None


class SqlMemoryStore(MemoryStore):
    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._clock = clock

    # --- Consultar ---------------------------------------------------------------------------------------------------

    def list_memories(self, user_id: str) -> list[Memory]:
        statement = (
            select(memories)
            .where(memories.c.user_id == user_id, memories.c.expires_at > self._clock())
            .order_by(memories.c.approved_at.desc())
        )
        with _transaction() as connection:
            return [_memory(row) for row in connection.execute(statement)]

    def get_pending_proposal(self, user_id: str, conversation_id: str) -> PendingLookup:
        statement = select(proposals).where(
            proposals.c.user_id == user_id,
            proposals.c.conversation_id == uuid.UUID(conversation_id),
            proposals.c.status == ProposalStatus.PENDING,
        )
        with _transaction() as connection:
            row = connection.execute(statement).one_or_none()
        if row is None:
            return PendingLookup()
        proposal = _proposal(row)
        now = self._clock()
        if proposal.expires_at > now:
            return PendingLookup(pending=proposal)
        with _transaction() as connection:
            expired = self._expire_proposals(connection, user_id, now)
        return PendingLookup(expired=next((item for item in expired if item.id == proposal.id), None))

    def was_rejected(self, user_id: str, category: MemoryCategory, content: str, evidence: str) -> bool:
        # Por categoría y no por clave: el modelo puede llamar de otra forma al mismo asunto.
        statement = select(proposals.c.content, proposals.c.evidence).where(
            proposals.c.user_id == user_id,
            proposals.c.category == category,
            proposals.c.status == ProposalStatus.REJECTED,
            proposals.c.resolved_at > self._clock() - REJECTION_COOLDOWN,
        )
        with _transaction() as connection:
            return any(repeats(content, evidence, *rejected) for rejected in connection.execute(statement))

    def get_memory_audit(self, user_id: str, limit: int = 100) -> list[MemoryAuditEntry]:
        statement = select(audit).where(audit.c.user_id == user_id).order_by(audit.c.id.desc()).limit(limit)
        with _transaction() as connection:
            rows = connection.execute(statement).all()
        return [MemoryAuditEntry.model_validate(_plain_values(row._mapping)) for row in reversed(rows)]

    # --- Proponer y decidir ------------------------------------------------------------------------------------------

    def propose_memory(
        self, user_id: str, conversation_id: str, trace_id: str, draft: MemoryDraft
    ) -> MemoryProposal:
        now = self._clock()
        with _transaction() as connection:
            self._clean_up(connection, user_id, now)
            count = connection.execute(
                select(func.count()).select_from(memories).where(memories.c.user_id == user_id)
            ).scalar_one()
            if draft.operation is Operation.CREATE and count >= MAX_MEMORIES_PER_USER:
                raise MemoryFull
            return self._insert_proposal(connection, user_id, conversation_id, trace_id, draft, now)

    def record_blocked(self, user_id: str, conversation_id: str, trace_id: str, reasons: list[str]) -> None:
        with _transaction() as connection:
            self._audit(
                connection,
                AuditEvent.BLOCKED,
                user_id,
                conversation_id=uuid.UUID(conversation_id),
                trace_id=uuid.UUID(trace_id),
                detail={"reasons": reasons},
            )

    def resolve_proposal(self, decision: MemoryDecision, revised: MemoryDraft | None = None) -> MemoryProposal | None:
        status = _STATUS_AFTER.get(decision.kind)
        if status is None:
            raise ValueError(f"{decision.kind} no cierra una propuesta sin guardarla")
        if (revised is not None) and decision.kind is not DecisionKind.EDIT:
            raise ValueError("Solo una edición abre otra versión de la propuesta")
        if decision.kind is DecisionKind.EDIT and revised is None:
            status = ProposalStatus.DISCARDED
        now = self._clock()
        with _transaction() as connection:
            closed = self._close(connection, decision, status, now)
            if closed is None:
                return None
            self._audit_decision(connection, decision, closed)
            if revised is None:
                return None
            return self._insert_proposal(
                connection, decision.user_id, closed.conversation_id, decision.trace_id, revised, now, parent=closed.id
            )

    # --- Escribir ----------------------------------------------------------------------------------------------------

    def commit_memory(self, decision: MemoryDecision) -> CommitResult:
        if decision.kind is not DecisionKind.APPROVE:
            raise ValueError("Solo se guarda un recuerdo con la aprobación explícita del usuario")
        now = self._clock()
        with _transaction() as connection:
            # Primero la propuesta: de dos aprobaciones simultáneas, solo una la encuentra pendiente.
            proposal = self._close(connection, decision, ProposalStatus.COMMITTED, now)
            if proposal is None:
                return self._not_claimed(connection, decision, now)
            self._audit_decision(connection, decision, proposal, approved=proposal.content)
            failure = self._try_write(connection, decision, proposal, now)
        if failure is not None:
            return CommitResult(outcome=failure)
        return self._verified(proposal)

    def delete_memory(self, user_id: str, memory_id: str) -> bool:
        try:
            key = uuid.UUID(memory_id)
        except ValueError:
            return False
        with _transaction() as connection:
            row = connection.execute(
                delete(memories).where(memories.c.id == key, memories.c.user_id == user_id).returning(memories)
            ).one_or_none()
            if row is not None:
                self._audit_memory(connection, AuditEvent.DELETED, _memory(row), {"requested_by": user_id})
        return row is not None

    def consolidate_memory(self, user_id: str) -> ConsolidationResult:
        with _transaction() as connection:
            return self._clean_up(connection, user_id, self._clock())

    # --- Detalle -----------------------------------------------------------------------------------------------------

    def _close(
        self, connection: Connection, decision: MemoryDecision, status: ProposalStatus, now: datetime
    ) -> MemoryProposal | None:
        """Pasa la propuesta de pendiente a `status`. `None` si no es suya, ya estaba resuelta o ha caducado."""
        row = connection.execute(
            update(proposals)
            .where(
                proposals.c.id == uuid.UUID(decision.proposal_id),
                proposals.c.user_id == decision.user_id,
                proposals.c.conversation_id == uuid.UUID(decision.conversation_id),
                proposals.c.status == ProposalStatus.PENDING,
                proposals.c.expires_at > now,
            )
            .values(status=status, resolved_at=now)
            .returning(proposals)
        ).one_or_none()
        return _proposal(row) if row is not None else None

    def _not_claimed(self, connection: Connection, decision: MemoryDecision, now: datetime) -> CommitResult:
        """La aprobación llega tarde o repetida: no se escribe nada."""
        written = connection.execute(
            select(memories).where(
                memories.c.user_id == decision.user_id,
                memories.c.source_proposal_id == uuid.UUID(decision.proposal_id),
            )
        ).one_or_none()
        if written is not None:
            return CommitResult(outcome="already_committed", memory=_memory(written))
        expired = self._expire_proposals(connection, decision.user_id, now)
        if any(proposal.id == decision.proposal_id for proposal in expired):
            return CommitResult(outcome="expired")
        return CommitResult(outcome="not_pending")

    def _try_write(
        self, connection: Connection, decision: MemoryDecision, proposal: MemoryProposal, now: datetime
    ) -> str | None:
        """Escribe dentro de un *savepoint*: si falla, se deshace solo la escritura y queda constancia del fallo."""
        try:
            with connection.begin_nested():
                if violations := find_violations(proposal.content):
                    raise _Conflict(",".join(violations))  # la política ha cambiado desde que se propuso
                memory = self._write(connection, proposal, now)
                self._audit_memory(connection, AuditEvent.WRITTEN, memory, {"operation": proposal.operation}, decision)
        except (_Conflict, IntegrityError) as error:
            # Repetirlo fallaría igual: se cierra.
            reason = str(error) if isinstance(error, _Conflict) else "key_already_exists"
            self._write_failed(connection, decision, proposal, ProposalStatus.CONFLICT, reason)
            return "conflict"
        except SQLAlchemyError as error:
            # Fallo del almacén: sigue pendiente, para poder aprobarla otra vez.
            self._write_failed(connection, decision, proposal, ProposalStatus.PENDING, type(error).__name__)
            return "failed"
        self._clean_up(connection, proposal.user_id, now)
        return None

    def _write(self, connection: Connection, proposal: MemoryProposal, now: datetime) -> Memory:
        self._expire_memories(connection, proposal.user_id, now)
        values = {
            "content": proposal.content,
            "source_proposal_id": uuid.UUID(proposal.id),
            "approved_at": now,
            "expires_at": expiry(proposal.category, now),
        }
        if proposal.operation is Operation.CREATE:
            statement = insert(memories).values(
                id=uuid.uuid4(),
                user_id=proposal.user_id,
                memory_key=proposal.memory_key,
                category=proposal.category,
                version=1,
                created_at=now,
                **values,
            )
        else:
            statement = (
                update(memories)
                .where(
                    memories.c.id == _as_uuid(proposal.target_memory_id),
                    memories.c.user_id == proposal.user_id,
                    # La versión que vio el usuario al aprobar el cambio.
                    memories.c.version == proposal.target_version,
                )
                .values(version=memories.c.version + 1, **values)
            )
        row = connection.execute(statement.returning(memories)).one_or_none()
        if row is None:
            raise _Conflict("version_conflict")
        return _memory(row)

    def _verified(self, proposal: MemoryProposal) -> CommitResult:
        """Lo relee después de confirmar la transacción: solo se anuncia como guardado lo que está en la base."""
        with _transaction() as connection:
            row = connection.execute(
                select(memories).where(
                    memories.c.user_id == proposal.user_id, memories.c.source_proposal_id == uuid.UUID(proposal.id)
                )
            ).one_or_none()
        if row is None or row.content != proposal.content:
            return CommitResult(outcome="failed")
        return CommitResult(outcome="committed", memory=_memory(row))

    def _insert_proposal(
        self,
        connection: Connection,
        user_id: str,
        conversation_id: str,
        trace_id: str,
        draft: MemoryDraft,
        now: datetime,
        parent: str | None = None,
    ) -> MemoryProposal:
        values = draft.model_dump(exclude={"target_memory_id"})
        try:
            with connection.begin_nested():
                row = connection.execute(
                    insert(proposals)
                    .values(
                        id=uuid.uuid4(),
                        user_id=user_id,
                        conversation_id=uuid.UUID(conversation_id),
                        origin_trace_id=uuid.UUID(trace_id),
                        parent_proposal_id=_as_uuid(parent),
                        target_memory_id=_as_uuid(draft.target_memory_id),
                        content_hash=fingerprint(draft.content),
                        status=ProposalStatus.PENDING,
                        created_at=now,
                        expires_at=now + PROPOSAL_TTL,
                        **values,
                    )
                    .returning(proposals)
                ).one()
        except IntegrityError:
            raise PendingProposalExists from None
        proposal = _proposal(row)
        self._audit(
            connection,
            AuditEvent.PROPOSED,
            user_id,
            conversation_id=uuid.UUID(conversation_id),
            trace_id=uuid.UUID(trace_id),
            proposal_id=uuid.UUID(proposal.id),
            memory_id=_as_uuid(proposal.target_memory_id),
            proposed_content=proposal.content,
            detail={
                "operation": proposal.operation,
                "category": proposal.category,
                "memory_key": proposal.memory_key,
                "justification": proposal.justification,
                "evidence": proposal.evidence,
                "parent_proposal_id": parent,
                "expires_at": proposal.expires_at.isoformat(),
            },
        )
        return proposal

    def _clean_up(self, connection: Connection, user_id: str, now: datetime) -> ConsolidationResult:
        return ConsolidationResult(
            expired_proposals=len(self._expire_proposals(connection, user_id, now)),
            expired_memories=self._expire_memories(connection, user_id, now),
            duplicates_removed=self._remove_duplicates(connection, user_id),
        )

    def _expire_proposals(self, connection: Connection, user_id: str, now: datetime) -> list[MemoryProposal]:
        rows = connection.execute(
            update(proposals)
            .where(
                proposals.c.user_id == user_id,
                proposals.c.status == ProposalStatus.PENDING,
                proposals.c.expires_at <= now,
            )
            .values(status=ProposalStatus.EXPIRED, resolved_at=now)
            .returning(proposals)
        ).all()
        expired = [_proposal(row) for row in rows]
        for proposal in expired:
            self._audit(
                connection,
                AuditEvent.DECISION,
                user_id,
                conversation_id=uuid.UUID(proposal.conversation_id),
                proposal_id=uuid.UUID(proposal.id),
                decision=DecisionKind.EXPIRED,
                proposed_content=proposal.content,
                detail={"expired_at": proposal.expires_at.isoformat()},
            )
        return expired

    def _expire_memories(self, connection: Connection, user_id: str, now: datetime) -> int:
        rows = connection.execute(
            delete(memories).where(memories.c.user_id == user_id, memories.c.expires_at <= now).returning(memories)
        ).all()
        for row in rows:
            self._audit_memory(connection, AuditEvent.MEMORY_EXPIRED, _memory(row), {})
        return len(rows)

    def _remove_duplicates(self, connection: Connection, user_id: str) -> int:
        """Dos asuntos con el mismo texto: se queda el aprobado más tarde. Lo parecido se resuelve al proponer."""
        rows = connection.execute(
            select(memories).where(memories.c.user_id == user_id).order_by(memories.c.approved_at.desc())
        ).all()
        kept: dict[str, Memory] = {}
        removed = 0
        for row in rows:
            memory = _memory(row)
            original = kept.setdefault(fingerprint(memory.content), memory)
            if original is not memory:
                connection.execute(delete(memories).where(memories.c.id == uuid.UUID(memory.id)))
                self._audit_memory(
                    connection, AuditEvent.DUPLICATE_REMOVED, memory, {"kept_memory_id": original.id}
                )
                removed += 1
        return removed

    def _write_failed(
        self,
        connection: Connection,
        decision: MemoryDecision,
        proposal: MemoryProposal,
        status: ProposalStatus,
        reason: str,
    ) -> None:
        connection.execute(
            update(proposals)
            .where(proposals.c.id == uuid.UUID(proposal.id))
            .values(
                status=status, resolved_at=None if status is ProposalStatus.PENDING else proposal.resolved_at
            )
        )
        self._audit(
            connection,
            AuditEvent.WRITE_FAILED,
            proposal.user_id,
            conversation_id=uuid.UUID(proposal.conversation_id),
            trace_id=uuid.UUID(decision.trace_id),
            proposal_id=uuid.UUID(proposal.id),
            proposed_content=proposal.content,
            detail={"reason": reason},
        )
        logger.error("Memoria: la propuesta %s se ha aprobado, pero no se ha guardado: %s", proposal.id, reason)

    def _audit_decision(
        self,
        connection: Connection,
        decision: MemoryDecision,
        proposal: MemoryProposal,
        approved: str | None = None,
    ) -> None:
        self._audit(
            connection,
            AuditEvent.DECISION,
            decision.user_id,
            conversation_id=uuid.UUID(decision.conversation_id),
            trace_id=uuid.UUID(decision.trace_id),
            proposal_id=uuid.UUID(proposal.id),
            decision=decision.kind,
            proposed_content=proposal.content,
            approved_content=approved,
            detail={"reasons": decision.reasons} if decision.reasons else {},
        )

    def _audit_memory(
        self,
        connection: Connection,
        event_name: AuditEvent,
        memory: Memory,
        detail: dict[str, Any],
        decision: MemoryDecision | None = None,
    ) -> None:
        self._audit(
            connection,
            event_name,
            memory.user_id,
            conversation_id=_as_uuid(decision.conversation_id) if decision else None,
            trace_id=_as_uuid(decision.trace_id) if decision else None,
            proposal_id=uuid.UUID(memory.source_proposal_id),
            memory_id=uuid.UUID(memory.id),
            memory_version=memory.version,
            approved_content=memory.content,
            detail={"memory_key": memory.memory_key, "expires_at": memory.expires_at.isoformat(), **detail},
        )

    def _audit(self, connection: Connection, event_name: AuditEvent, user_id: str, **values: Any) -> None:
        connection.execute(
            insert(audit).values(
                occurred_at=self._clock(), event=event_name, user_id=user_id, **{"detail": {}, **values}
            )
        )
