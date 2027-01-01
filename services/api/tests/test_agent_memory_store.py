"""Almacén de la memoria (`SqlMemoryStore`) sobre SQLite: persistencia, autorización, idempotencia, aislamiento y registro."""

import json
import re
import sqlite3
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from app.agent.memory import sql_store
from app.agent.memory.evaluation import build_draft
from app.agent.memory.models import (
    AuditEvent,
    DecisionKind,
    MemoryCategory,
    MemoryDecision,
    Operation,
    ProposalStatus,
)
from app.agent.memory.policy import MAX_MEMORIES_PER_USER
from app.agent.memory.sql_store import SqlMemoryStore
from app.agent.memory.store import MemoryFull, MemoryStorageError, PendingProposalExists
from app.database import dispose_engine, get_engine
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DatabaseError, OperationalError

from tests.memory_double import RULE, Clock, candidate

ANA, LUIS = "usuario-ana", "usuario-luis"
CHAT, OTHER_CHAT = str(uuid.uuid4()), str(uuid.uuid4())


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(clock):
    return SqlMemoryStore(clock)


def draft(store, user=ANA, **changes):
    item = candidate(**changes)
    by_key = {memory.memory_key: memory for memory in store.list_memories(user)}
    outcome = build_draft(item, item.content, item.evidence, item.justification, by_key.get)
    assert outcome.draft, outcome
    return outcome.draft


def propose(store, user=ANA, chat=CHAT, **changes):
    return store.propose_memory(user, chat, str(uuid.uuid4()), draft(store, user, **changes))


def decide(proposal, kind=DecisionKind.APPROVE, **changes):
    fields = {
        "proposal_id": proposal.id,
        "user_id": proposal.user_id,
        "conversation_id": proposal.conversation_id,
        "trace_id": str(uuid.uuid4()),
        "kind": kind,
    }
    return MemoryDecision(**{**fields, **changes})


def remember(store, user=ANA, chat=CHAT, **changes):
    result = store.commit_memory(decide(propose(store, user, chat, **changes)))
    assert result.outcome == "committed"
    return result.memory


def events(store, user=ANA):
    return [entry.event for entry in store.get_memory_audit(user)]


def rows(table):
    with get_engine().connect() as connection:
        return connection.execute(select(func.count()).select_from(table)).scalar_one()


# --- Proponer no es escribir -------------------------------------------------------------------------------------------


def test_a_proposal_is_pending_and_writes_no_memory(store, clock):
    proposal = propose(store)
    assert store.get_pending_proposal(ANA, CHAT).pending == proposal
    assert (proposal.status, proposal.operation, proposal.content) == ("pending", "create", RULE)
    assert (proposal.expires_at - clock()).total_seconds() == 24 * 3600
    assert store.list_memories(ANA) == [] and rows(sql_store.memories) == 0
    (entry,) = store.get_memory_audit(ANA)
    assert (entry.event, entry.proposal_id, entry.proposed_content) == (AuditEvent.PROPOSED, proposal.id, RULE)
    assert entry.detail["evidence"] and entry.detail["justification"] and entry.trace_id == proposal.origin_trace_id


def test_only_one_pending_proposal_per_conversation(store):
    propose(store)
    with pytest.raises(PendingProposalExists):
        propose(store, carrier="MRW")
    assert propose(store, chat=OTHER_CHAT).status == "pending"
    assert propose(store, user=LUIS).status == "pending"


def test_simultaneous_proposals_leave_only_one(store):
    store.list_memories(ANA)  # crea las tablas

    def attempt(carrier):
        try:
            return propose(store, carrier=carrier)
        except PendingProposalExists:
            return None

    with ThreadPoolExecutor(4) as pool:
        created = [item for item in pool.map(attempt, ["SEUR", "MRW", "DHL", "UPS"]) if item]
    assert len(created) == 1 and rows(sql_store.proposals) == 1


# --- Aprobar -----------------------------------------------------------------------------------------------------------


def test_an_approval_writes_exactly_what_was_proposed_and_is_audited(store, clock):
    proposal = propose(store)
    decision = decide(proposal)
    result = store.commit_memory(decision)
    assert result.outcome == "committed"
    (memory,) = store.list_memories(ANA)
    assert memory == result.memory
    assert (memory.content, memory.version, memory.memory_key) == (RULE, 1, "carrier_rule:seur:es")
    assert memory.source_proposal_id == proposal.id and (memory.expires_at - clock()).days == 180
    assert store.get_pending_proposal(ANA, CHAT).pending is None
    _, decided, written = store.get_memory_audit(ANA)
    assert (decided.event, decided.decision, decided.user_id) == (AuditEvent.DECISION, DecisionKind.APPROVE, ANA)
    assert (decided.proposed_content, decided.approved_content) == (RULE, RULE)
    assert (written.event, written.memory_id, written.memory_version) == (AuditEvent.WRITTEN, memory.id, 1)
    assert decided.proposal_id == written.proposal_id == proposal.id and decided.trace_id == decision.trace_id


@pytest.mark.parametrize("kind", [kind for kind in DecisionKind if kind is not DecisionKind.APPROVE])
def test_no_other_decision_can_write(store, kind):
    proposal = propose(store)
    with pytest.raises(ValueError, match="aprobación explícita"):
        store.commit_memory(decide(proposal, kind))
    assert store.list_memories(ANA) == []


def test_repeating_an_approval_does_not_write_twice(store):
    decision = decide(propose(store))
    first, second = store.commit_memory(decision), store.commit_memory(decision)
    assert (first.outcome, second.outcome) == ("committed", "already_committed")
    assert second.memory == first.memory and rows(sql_store.memories) == 1
    assert events(store).count(AuditEvent.WRITTEN) == 1


def test_simultaneous_approvals_write_once(store):
    decision = decide(propose(store))
    with ThreadPoolExecutor(4) as pool:
        outcomes = sorted(result.outcome for result in pool.map(store.commit_memory, [decision] * 4))
    assert outcomes == ["already_committed"] * 3 + ["committed"]
    assert rows(sql_store.memories) == 1


def test_an_expired_proposal_can_never_be_approved(store, clock):
    proposal = propose(store)
    clock.advance(hours=24)
    assert store.commit_memory(decide(proposal)).outcome == "expired"
    clock.advance(hours=-24)  # ni aunque el reloj vuelva atrás
    assert store.commit_memory(decide(proposal)).outcome == "not_pending"
    assert store.list_memories(ANA) == []
    assert store.get_memory_audit(ANA)[-1].decision is DecisionKind.EXPIRED


def test_looking_up_an_expired_proposal_closes_it_once(store, clock):
    proposal = propose(store)
    clock.advance(hours=25)
    lookup = store.get_pending_proposal(ANA, CHAT)
    assert lookup.pending is None and lookup.expired.id == proposal.id
    assert store.get_pending_proposal(ANA, CHAT).expired is None
    assert propose(store).status == "pending"


# --- Rechazar, descartar y editar --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "status"),
    [
        (DecisionKind.REJECT, ProposalStatus.REJECTED),
        (DecisionKind.AMBIGUOUS, ProposalStatus.DISCARDED),
        (DecisionKind.UNRELATED, ProposalStatus.DISCARDED),
        (DecisionKind.EDIT, ProposalStatus.DISCARDED),  # una edición sin texto válido
    ],
)
def test_other_decisions_close_the_proposal_and_are_recorded(store, kind, status):
    proposal = propose(store)
    store.resolve_proposal(decide(proposal, kind, reasons=["motivo"]))
    assert store.get_pending_proposal(ANA, CHAT).pending is None and store.list_memories(ANA) == []
    with get_engine().connect() as connection:
        assert connection.execute(select(sql_store.proposals.c.status)).scalar_one() == status
    entry = store.get_memory_audit(ANA)[-1]
    assert (entry.decision, entry.proposed_content, entry.approved_content) == (kind, RULE, None)
    assert entry.detail == {"reasons": ["motivo"]}
    assert store.commit_memory(decide(proposal)).outcome == "not_pending"


def test_an_approval_cannot_go_through_the_path_that_does_not_write(store):
    proposal = propose(store)
    with pytest.raises(ValueError):
        store.resolve_proposal(decide(proposal))
    with pytest.raises(ValueError):
        store.resolve_proposal(decide(proposal, DecisionKind.REJECT), draft(store))


def test_an_edit_opens_another_proposal_that_needs_its_own_approval(store):
    original = propose(store)
    changed = draft(store, content="SEUR ya no cubre los pueblos de Teruel; hay que usar el carrier local.")
    revised = store.resolve_proposal(decide(original, DecisionKind.EDIT), changed)
    assert revised.parent_proposal_id == original.id and revised.status == "pending"
    assert store.list_memories(ANA) == []
    assert store.commit_memory(decide(original)).outcome == "not_pending"
    assert store.commit_memory(decide(revised)).memory.content == changed.content


def test_a_recent_rejection_is_remembered_to_avoid_insisting(store, clock):
    said = "SEUR ya no cubre esa zona rural de Zaragoza"
    category = MemoryCategory.CARRIER_RULE
    store.resolve_proposal(decide(propose(store), DecisionKind.REJECT))
    assert store.was_rejected(ANA, category, RULE, said)
    # Lo mismo, redactado por el modelo de otra manera: las palabras del usuario no traen nada nuevo.
    assert store.was_rejected(ANA, category, "En la zona rural de Zaragoza SEUR no da cobertura desde enero.", said)
    # Otro lugar, lo contrario u otra persona sí son algo nuevo.
    other = said.replace("Zaragoza", "Teruel")
    assert not store.was_rejected(ANA, category, RULE.replace("Zaragoza", "Teruel"), other)
    assert not store.was_rejected(ANA, category, "SEUR cubre la zona rural de Zaragoza.", "SEUR cubre Zaragoza")
    assert not store.was_rejected(ANA, MemoryCategory.INCIDENT_CONTEXT, RULE, said)
    assert not store.was_rejected(LUIS, category, RULE, said)
    clock.advance(days=31)
    assert not store.was_rejected(ANA, category, RULE, said)


# --- Actualizar --------------------------------------------------------------------------------------------------------


def test_a_second_rule_of_the_same_carrier_updates_the_memory_instead_of_adding_another(store):
    first = remember(store)
    proposal = propose(store, content="SEUR tampoco recoge los sábados en Zaragoza.")
    assert (proposal.operation, proposal.target_memory_id, proposal.target_version) == (Operation.UPDATE, first.id, 1)
    assert proposal.content.startswith("SEUR ya no cubre") and "sábados" in proposal.content
    second = store.commit_memory(decide(proposal)).memory
    assert (second.id, second.version) == (first.id, 2) and rows(sql_store.memories) == 1
    # La versión anterior sigue en el registro.
    written = [entry for entry in store.get_memory_audit(ANA) if entry.event is AuditEvent.WRITTEN]
    assert [(entry.memory_version, entry.approved_content) for entry in written] == [(1, RULE), (2, proposal.content)]


def test_an_update_of_something_that_has_changed_is_not_written(store):
    remember(store)
    here = propose(store, content="SEUR tampoco recoge los sábados en Zaragoza.")
    there = propose(store, chat=OTHER_CHAT, content="SEUR tampoco recoge los domingos en Zaragoza.")
    assert store.commit_memory(decide(there)).outcome == "committed"
    assert store.commit_memory(decide(here)).outcome == "conflict"
    (memory,) = store.list_memories(ANA)
    assert "domingos" in memory.content and "sábados" not in memory.content
    assert store.get_memory_audit(ANA)[-1].detail == {"reason": "version_conflict"}
    assert store.get_pending_proposal(ANA, CHAT).pending is None


def test_two_conversations_cannot_create_the_same_subject_twice(store):
    here, there = propose(store), propose(store, chat=OTHER_CHAT)
    assert [store.commit_memory(decide(item)).outcome for item in (here, there)] == ["committed", "conflict"]
    assert rows(sql_store.memories) == 1


# --- Aislamiento entre usuarios ----------------------------------------------------------------------------------------


def test_a_user_cannot_see_decide_or_delete_what_belongs_to_another(store):
    memory = remember(store)
    proposal = propose(store, carrier="MRW")
    assert store.list_memories(LUIS) == [] and store.get_memory_audit(LUIS) == []
    assert store.retrieve_memory(LUIS, "¿SEUR cubre la zona rural de Zaragoza?") == []
    # Aunque conozca los identificadores: la propuesta y la conversación son de otra persona.
    assert store.get_pending_proposal(LUIS, CHAT).pending is None
    assert store.commit_memory(decide(proposal, user_id=LUIS)).outcome == "not_pending"
    store.resolve_proposal(decide(proposal, DecisionKind.REJECT, user_id=LUIS))
    assert store.delete_memory(LUIS, memory.id) is False
    assert store.get_pending_proposal(ANA, CHAT).pending == proposal and store.list_memories(ANA) == [memory]


def test_the_same_subject_of_two_users_is_two_memories(store):
    assert remember(store).memory_key == remember(store, LUIS).memory_key
    assert len(store.list_memories(ANA)) == len(store.list_memories(LUIS)) == 1


def test_a_proposal_is_only_resolved_from_its_own_conversation(store):
    proposal = propose(store)
    assert store.commit_memory(decide(proposal, conversation_id=OTHER_CHAT)).outcome == "not_pending"
    assert store.list_memories(ANA) == []


# --- Recordar ----------------------------------------------------------------------------------------------------------


@pytest.fixture
def three_memories(store):
    remember(store)
    remember(
        store,
        category="incident_context",
        carrier=None,
        country="US",
        subject="Los Ángeles",
        content="Los retrasos en Los Ángeles de enero de 2027 son por la huelga portuaria, no por TrackFlow.",
    )
    remember(
        store,
        category="client_report_preference",
        carrier=None,
        country=None,
        subject="cosméticos",
        content="El cliente de cosméticos quiere su reporte mensual con el desglose de devoluciones primero.",
    )
    return store


@pytest.mark.parametrize(
    ("question", "found"),
    [
        ("¿Puedo mandar algo con SEUR a Huesca?", ["carrier_rule"]),
        ("¿Qué transportista cubre la zona rural de Zaragoza?", ["carrier_rule"]),
        ("¿Por qué hay tantos retrasos en Los Ángeles?", ["incident_context"]),
        ("¿Cómo quiere el informe mensual el cliente de cosméticos?", ["client_report_preference"]),
        ("¿Cuántas zapatillas hay en Los Ángeles?", []),
        ("¿Cuánto cuesta almacenar un metro cúbico en Zaragoza?", []),
        ("¿Cuál es la política de devoluciones?", []),
        ("Gracias", []),
    ],
)
def test_only_the_memories_that_matter_are_retrieved(three_memories, question, found):
    assert [memory.category for memory in three_memories.retrieve_memory(ANA, question)] == found


def test_a_memory_that_the_policy_no_longer_allows_is_not_retrieved(store):
    remember(store)
    with get_engine().begin() as connection:
        connection.execute(text("update agent_memory set content = 'SEUR entrega en la calle Alfonso de Zaragoza.'"))
    assert store.retrieve_memory(ANA, "¿SEUR reparte en Zaragoza?") == []


# --- Olvidar -----------------------------------------------------------------------------------------------------------


def test_memories_expire_by_category_and_the_log_remains(three_memories, clock):
    store = three_memories
    clock.advance(days=14)
    assert {memory.category for memory in store.list_memories(ANA)} == {
        MemoryCategory.CARRIER_RULE,
        MemoryCategory.CLIENT_REPORT_PREFERENCE,
    }
    assert rows(sql_store.memories) == 3  # ya no se usa, aunque todavía no se haya limpiado
    assert store.consolidate_memory(ANA).expired_memories == 1
    assert store.consolidate_memory(ANA).expired_memories == 0
    clock.advance(days=166)
    assert [memory.category for memory in store.list_memories(ANA)] == [MemoryCategory.CLIENT_REPORT_PREFERENCE]
    clock.advance(days=185)
    assert store.list_memories(ANA) == []
    assert AuditEvent.MEMORY_EXPIRED in events(store) and events(store).count(AuditEvent.WRITTEN) == 3


def test_approving_a_new_version_renews_the_expiry(store, clock):
    remember(store)
    clock.advance(days=170)
    renewed = remember(store, content="SEUR tampoco recoge los sábados en Zaragoza.")
    assert (renewed.expires_at - clock()).days == 180


def test_consolidation_removes_exact_duplicates_and_keeps_the_latest(store, clock):
    preference = {"category": "client_report_preference", "carrier": None, "country": None}
    content = "La marca de moda quiere su reporte mensual con las devoluciones primero."
    remember(store, subject="moda", content=content, **preference)
    clock.advance(minutes=1)
    # Otro asunto con el mismo texto; la limpieza se hace al guardar.
    latest = remember(store, subject="marca textil", content=content.upper(), **preference)
    assert store.list_memories(ANA) == [latest]
    removed = next(entry for entry in store.get_memory_audit(ANA) if entry.event is AuditEvent.DUPLICATE_REMOVED)
    assert removed.detail["kept_memory_id"] == latest.id and removed.approved_content == content


def test_the_owner_can_delete_a_memory_and_the_log_remains(store):
    memory = remember(store)
    assert store.delete_memory(ANA, memory.id) is True
    assert store.delete_memory(ANA, memory.id) is False and store.delete_memory(ANA, "no-es-un-id") is False
    assert store.list_memories(ANA) == [] and events(store)[-1] is AuditEvent.DELETED


def test_there_is_a_maximum_of_memories_per_user(store, monkeypatch):
    assert MAX_MEMORIES_PER_USER == 50
    monkeypatch.setattr(sql_store, "MAX_MEMORIES_PER_USER", 1)
    remember(store)
    with pytest.raises(MemoryFull):
        propose(store, carrier="MRW")
    assert propose(store, content="SEUR tampoco recoge los sábados en Zaragoza.").operation is Operation.UPDATE


# --- Registro ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("statement", ["update agent_memory_audit set user_id = 'x'", "delete from agent_memory_audit"])
def test_the_log_cannot_be_changed(store, statement):
    remember(store)
    with pytest.raises(DatabaseError, match="solo inserción"), get_engine().begin() as connection:
        connection.execute(text(statement))
    assert len(store.get_memory_audit(ANA)) == 3


def test_a_blocked_candidate_is_recorded_without_its_content(store):
    store.record_blocked(ANA, CHAT, str(uuid.uuid4()), ["location"])
    (entry,) = store.get_memory_audit(ANA)
    assert (entry.event, entry.detail, entry.proposed_content) == (AuditEvent.BLOCKED, {"reasons": ["location"]}, None)


def test_the_log_returns_the_latest_entries_in_order(store):
    remember(store)
    store.consolidate_memory(ANA)
    assert [entry.event for entry in store.get_memory_audit(ANA, limit=2)] == [AuditEvent.DECISION, AuditEvent.WRITTEN]


# --- Fallos y persistencia ---------------------------------------------------------------------------------------------


def test_a_failed_write_is_recorded_and_can_be_retried(store, monkeypatch):
    decision = decide(propose(store))

    def broken(*args):
        raise OperationalError("insert", {}, sqlite3.OperationalError("disk I/O error"))

    with monkeypatch.context() as patch:
        patch.setattr(SqlMemoryStore, "_write", broken)
        assert store.commit_memory(decision).outcome == "failed"
    assert store.list_memories(ANA) == []
    last = store.get_memory_audit(ANA)[-1]
    assert (last.event, last.detail) == (AuditEvent.WRITE_FAILED, {"reason": "OperationalError"})
    assert store.commit_memory(decision).outcome == "committed"


def test_a_write_that_cannot_be_read_back_is_not_announced_as_done(store, monkeypatch):
    decision = decide(propose(store))
    original = SqlMemoryStore._write

    def lost(self, connection, proposal, now):
        memory = original(self, connection, proposal, now)
        connection.execute(sql_store.delete(sql_store.memories))
        return memory

    monkeypatch.setattr(SqlMemoryStore, "_write", lost)
    assert store.commit_memory(decision).outcome == "failed"


def test_a_policy_change_between_the_proposal_and_the_approval_stops_the_write(store, monkeypatch):
    decision = decide(propose(store))
    monkeypatch.setattr(sql_store, "find_violations", lambda content: ["location"])
    assert store.commit_memory(decision).outcome == "conflict"
    assert store.list_memories(ANA) == []


def test_a_database_failure_is_a_controlled_error_without_details(store, monkeypatch):
    unreachable = create_engine("postgresql+psycopg://nadie:x@127.0.0.1:1/nada", connect_args={"connect_timeout": 1})
    monkeypatch.setattr(sql_store, "get_engine", lambda: unreachable)
    with pytest.raises(MemoryStorageError) as error:
        store.list_memories(ANA)
    assert "nadie" not in str(error.value)


def test_memory_survives_a_restart_of_the_process(store):
    """Otro proceso de Python, con la misma base, encuentra el recuerdo y la propuesta pendiente."""
    memory = remember(store)
    proposal = propose(store, carrier="MRW")
    dispose_engine()
    code = f"""
import json
from datetime import UTC, datetime
from app.agent.memory.sql_store import SqlMemoryStore
store = SqlMemoryStore(lambda: datetime(2027, 1, 2, tzinfo=UTC))
print(json.dumps([store.list_memories({ANA!r})[0].id, store.get_pending_proposal({ANA!r}, {CHAT!r}).pending.id]))
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True)
    assert json.loads(result.stdout) == [memory.id, proposal.id]


# --- Migración ---------------------------------------------------------------------------------------------------------

SQL = (Path(__file__).parents[1] / sql_store.MIGRATION_FILE).read_text(encoding="utf-8")


@pytest.mark.parametrize("table", [sql_store.memories, sql_store.proposals, sql_store.audit], ids=lambda table: table.name)
def test_the_migration_has_the_same_columns_as_the_table(table):
    body = SQL.split(f"create table if not exists public.{table.name} (")[1].split("\n    constraint")[0]
    assert re.findall(r"^\s+(\w+)\s", body, flags=re.M) == [column.name for column in table.columns]


@pytest.mark.parametrize(
    ("constraint", "values"),
    [
        ("agent_memory_category_check", MemoryCategory),
        ("agent_memory_proposals_category_check", MemoryCategory),
        ("agent_memory_proposals_operation_check", Operation),
        ("agent_memory_proposals_status_check", ProposalStatus),
        ("agent_memory_audit_event_check", AuditEvent),
        ("agent_memory_audit_decision_check", DecisionKind),
    ],
)
def test_postgres_accepts_every_value_of_the_code(constraint, values):
    """Las restricciones viven solo en PostgreSQL: SQLite no avisaría de un valor nuevo."""
    allowed = re.search(rf"constraint {constraint}\s+check \(\w+ in \((.*?)\)\)", SQL, flags=re.S).group(1)
    assert set(re.findall(r"'(\w+)'", allowed)) == set(values)


def test_memory_never_touches_the_collections_of_the_rag():
    """Condición innegociable del hito: el paquete de la memoria no conoce Qdrant ni `trackflow_knowledge`."""
    folder = Path(sql_store.__file__).parent
    code = "\n".join(path.read_text(encoding="utf-8") for path in folder.glob("*.py"))
    assert not re.search(r"import qdrant|qdrant_client|_knowledge\b|data\.p(ipelines|rocess)|upsert", code)
    assert {table.name for table in sql_store.metadata.sorted_tables} == {
        "agent_memory",
        "agent_memory_proposals",
        "agent_memory_audit",
    }
