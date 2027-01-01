"""Memoria del agente contra PostgreSQL real (opcional): migración, concurrencia, registro de solo inserción y permisos.

Se salta si no se define `MEMORY_TEST_DATABASE_URL`, que debe apuntar a un PostgreSQL **local y desechable** con la
migración `20270101120000_agent_memory.sql` aplicada (y los roles de Supabase `anon`, `authenticated` y `service_role`
creados antes, como en el resto de migraciones). Por seguridad solo se aceptan `localhost` y `127.0.0.1`: nunca Supabase.

    $env:MEMORY_TEST_DATABASE_URL = "postgresql+psycopg://postgres:postgres@127.0.0.1:15432/trackflow"
    uv run pytest tests/test_agent_memory_postgres.py
"""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.agent.memory import sql_store
from app.agent.memory.models import AuditEvent, DecisionKind
from app.agent.memory.sql_store import SqlMemoryStore
from app.agent.memory.store import MemoryStorageError, PendingProposalExists
from app.database import dispose_engine, get_engine
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.memory_double import RULE, Clock
from tests.test_agent_memory_store import decide, draft, propose

URL = os.environ.get("MEMORY_TEST_DATABASE_URL", "").strip()
CHAT = str(uuid.uuid4())

pytestmark = pytest.mark.skipif(not URL, reason="MEMORY_TEST_DATABASE_URL sin definir (PostgreSQL local opcional)")


@pytest.fixture(autouse=True)
def postgres(monkeypatch):
    if make_url(URL).host not in ("localhost", "127.0.0.1"):
        pytest.fail("MEMORY_TEST_DATABASE_URL debe ser un PostgreSQL local y desechable")
    dispose_engine()
    monkeypatch.setenv("DATABASE_URL", URL)


@pytest.fixture
def clock():
    return Clock(datetime.now(UTC))


@pytest.fixture
def store(clock):
    return SqlMemoryStore(clock)


@pytest.fixture
def user():
    """Un usuario nuevo en cada test: el registro no se puede vaciar."""
    return f"prueba-{uuid.uuid4()}"


def test_the_whole_cycle_on_postgres(store, clock, user):
    assert get_engine().dialect.name == "postgresql"
    proposal = propose(store, user, CHAT)
    assert store.get_pending_proposal(user, CHAT).pending == proposal
    memory = store.commit_memory(decide(proposal)).memory
    assert store.list_memories(user) == [memory] and memory.content == RULE
    assert memory.expires_at.tzinfo is not None and (memory.expires_at - clock()).days == 180
    update = propose(store, user, CHAT, content="SEUR tampoco recoge los sábados en Zaragoza.")
    assert store.commit_memory(decide(update)).memory.version == 2
    assert store.commit_memory(decide(update)).outcome == "already_committed"
    rejected = propose(store, user, CHAT, carrier="MRW")
    store.resolve_proposal(decide(rejected, DecisionKind.REJECT, reasons=["motivo"]))
    assert store.was_rejected(user, rejected.category, rejected.content, rejected.evidence)
    clock.advance(days=181)
    assert store.list_memories(user) == [] and store.consolidate_memory(user).expired_memories == 1
    audit = store.get_memory_audit(user)
    assert [entry.event for entry in audit].count(AuditEvent.WRITTEN) == 2
    assert next(entry for entry in audit if entry.decision is DecisionKind.REJECT).detail == {"reasons": ["motivo"]}


def test_simultaneous_requests_on_postgres(store, user):
    def attempt(carrier):
        try:
            return propose(store, user, CHAT, carrier=carrier)
        except PendingProposalExists:
            return None

    with ThreadPoolExecutor(4) as pool:
        (proposal,) = [item for item in pool.map(attempt, ["SEUR", "MRW", "DHL", "UPS"]) if item]
        outcomes = sorted(result.outcome for result in pool.map(store.commit_memory, [decide(proposal)] * 4))
    assert outcomes == ["already_committed"] * 3 + ["committed"] and len(store.list_memories(user)) == 1


def test_two_conversations_creating_the_same_subject_at_once(store, user):
    proposals = [propose(store, user, str(uuid.uuid4())) for _ in range(4)]
    with ThreadPoolExecutor(4) as pool:
        outcomes = sorted(result.outcome for result in pool.map(store.commit_memory, map(decide, proposals)))
    assert outcomes == ["committed"] + ["conflict"] * 3 and len(store.list_memories(user)) == 1


@pytest.mark.parametrize(
    "statement",
    ["update agent_memory_audit set user_id = 'x'", "delete from agent_memory_audit", "truncate agent_memory_audit"],
)
def test_the_log_cannot_be_changed_even_by_the_owner(store, user, statement):
    propose(store, user, CHAT)
    with pytest.raises(DBAPIError, match="solo inserción"), get_engine().begin() as connection:
        connection.execute(text(statement))
    assert len(store.get_memory_audit(user)) == 1


@pytest.mark.parametrize("role", ["anon", "authenticated", "service_role"])
@pytest.mark.parametrize("table", ["agent_memory", "agent_memory_proposals", "agent_memory_audit"])
def test_the_rest_api_of_supabase_cannot_read_the_memory(role, table):
    with get_engine().connect() as connection:
        connection.execute(text(f"set local role {role}"))
        with pytest.raises(DBAPIError, match="permission denied"):
            connection.execute(text(f"select 1 from public.{table}"))


def test_the_constraints_reject_what_the_code_would_never_write(store, user):
    values = draft(store, user).model_dump(include={"category", "memory_key", "content"})
    insert = text(
        "insert into agent_memory (id, user_id, memory_key, category, content, version, source_proposal_id, created_at,"
        " approved_at, expires_at) values (:id, :user_id, :memory_key, :category, :content, 1, :id, now(), now(), now())"
    )
    for change in ({"category": "customer_address"}, {"content": "x" * 501}):
        with pytest.raises(IntegrityError), get_engine().begin() as connection:
            connection.execute(insert, {"id": uuid.uuid4(), "user_id": user, **values, **change})


def test_the_migration_can_be_repeated_without_losing_data(store, user):
    memory = store.commit_memory(decide(propose(store, user, CHAT))).memory
    script = (Path(__file__).parents[1] / sql_store.MIGRATION_FILE).read_text(encoding="utf-8")
    connection = get_engine().raw_connection()
    try:
        connection.driver_connection.autocommit = True
        connection.driver_connection.execute(script)
    finally:
        connection.invalidate()
    assert store.list_memories(user) == [memory]


def test_without_the_migration_the_failure_is_controlled(store, user, monkeypatch):
    url = make_url(URL).set(database="postgres")
    dispose_engine()
    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
    with pytest.raises(MemoryStorageError):
        store.list_memories(user)
