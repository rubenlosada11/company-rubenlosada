"""La memoria por HTTP: la identidad sale del token, y cada usuario ve, aprueba y borra solo lo suyo."""

import uuid

import pytest
from app.agent import service
from app.agent.memory.sql_store import SqlMemoryStore
from app.agent.memory.store import MemoryStorageError
from app.agent.memory.structured import MemoryModelError

from tests.conftest import bearer
from tests.memory_double import APPROVE, CORRECTION, RULE, make_memory, memorable
from tests.test_agent import FakeRag, make_agent, plan


@pytest.fixture
def agent(monkeypatch):
    memory = make_memory({CORRECTION: memorable()}, {"Sí": APPROVE})
    built = make_agent(FakeRag(), plan(), memory=memory)
    monkeypatch.setattr(service, "_agent", built)
    # Las rutas de consulta usan el reloj real: el mismo día que el de los dobles.
    monkeypatch.setattr("app.routes.agent.SqlMemoryStore", lambda: memory.store)
    return built


@pytest.fixture
def ana(make_user):
    return bearer(make_user("ana@trackflow.test"))


@pytest.fixture
def luis(make_user):
    return bearer(make_user("luis@trackflow.test"))


def ask(client, headers, question, conversation_id=None):
    body = {"question": question, **({"conversation_id": conversation_id} if conversation_id else {})}
    response = client.post("/agent/query", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def remember(client, headers):
    first = ask(client, headers, CORRECTION)
    return ask(client, headers, "Sí", first["conversation_id"])


def test_the_whole_cycle_over_http(anon_client, agent, ana):
    first = ask(anon_client, ana, CORRECTION)
    proposal = first["memory"]["proposal"]
    assert (proposal["content"], proposal["operation"], proposal["current"]) == (RULE, "create", None)
    assert anon_client.get("/agent/memories", headers=ana).json() == []

    second = ask(anon_client, ana, "Sí", first["conversation_id"])
    assert second["conversation_id"] == first["conversation_id"]
    assert second["memory"] == {
        "available": True,
        "decision": "APPROVE",
        "outcome": "committed",
        "recalled": [],
        "proposal": None,
    }
    (memory,) = anon_client.get("/agent/memories", headers=ana).json()
    assert (memory["content"], memory["memory_key"], memory["version"]) == (RULE, "carrier_rule:seur:es", 1)
    audit = anon_client.get("/agent/memories/audit", headers=ana).json()
    assert [entry["event"] for entry in audit] == ["proposed", "decision", "memory_written"]
    assert audit[1]["trace_id"] == second["trace_id"] and audit[2]["memory_id"] == memory["id"]

    url = f"/agent/memories/{memory['id']}"
    assert anon_client.delete(url, headers=ana).status_code == 204
    assert anon_client.delete(url, headers=ana).status_code == 404
    assert anon_client.get("/agent/memories", headers=ana).json() == []
    assert anon_client.get("/agent/memories/audit?limit=1", headers=ana).json()[0]["event"] == "memory_deleted"


def test_without_the_conversation_an_approval_does_nothing(anon_client, agent, ana):
    ask(anon_client, ana, CORRECTION)
    assert ask(anon_client, ana, "Sí")["memory"]["decision"] is None
    assert anon_client.get("/agent/memories", headers=ana).json() == []


def test_another_user_cannot_approve_see_or_delete(anon_client, agent, ana, luis):
    first = ask(anon_client, ana, CORRECTION)
    assert ask(anon_client, luis, "Sí", first["conversation_id"])["memory"]["decision"] is None
    ask(anon_client, ana, "Sí", first["conversation_id"])
    (memory,) = anon_client.get("/agent/memories", headers=ana).json()
    assert anon_client.get("/agent/memories", headers=luis).json() == []
    assert anon_client.get("/agent/memories/audit", headers=luis).json() == []
    denied = anon_client.delete(f"/agent/memories/{memory['id']}", headers=luis)
    missing = anon_client.delete(f"/agent/memories/{uuid.uuid4()}", headers=luis)
    assert denied.status_code == 404 and denied.json() == missing.json()
    assert len(anon_client.get("/agent/memories", headers=ana).json()) == 1


@pytest.mark.parametrize("field", ["user_id", "approved", "memory", "decision"])
def test_the_body_cannot_carry_an_identity_or_an_approval(anon_client, agent, ana, field):
    body = {"question": "Sí", field: "x"}
    assert anon_client.post("/agent/query", json=body, headers=ana).status_code == 422


def test_an_invented_conversation_is_422(anon_client, agent, ana):
    body = {"question": "Sí", "conversation_id": "la-de-otro"}
    assert anon_client.post("/agent/query", json=body, headers=ana).status_code == 422


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/agent/memories"), ("GET", "/agent/memories/audit"), ("DELETE", f"/agent/memories/{uuid.uuid4()}")],
)
def test_the_routes_need_a_token_and_fail_in_a_controlled_way(anon_client, agent, ana, monkeypatch, method, path):
    assert anon_client.request(method, path).status_code == 401

    def broken(*args, **kwargs):
        raise MemoryStorageError("detalle interno")

    for name in ("list_memories", "get_memory_audit", "delete_memory"):
        monkeypatch.setattr(SqlMemoryStore, name, broken)
    response = anon_client.request(method, path, headers=ana)
    assert response.status_code == 503 and "detalle interno" not in response.text


def test_a_decision_that_cannot_be_classified_is_503_and_can_be_repeated(anon_client, agent, ana):
    first = ask(anon_client, ana, CORRECTION)
    agent_memory = make_memory({}, {"Sí": MemoryModelError("caído")})
    service._agent, working = make_agent(FakeRag(), plan(), memory=agent_memory), service._agent
    body = {"question": "Sí", "conversation_id": first["conversation_id"]}
    assert anon_client.post("/agent/query", json=body, headers=ana).status_code == 503
    service._agent = working
    assert ask(anon_client, ana, "Sí", first["conversation_id"])["memory"]["outcome"] == "committed"
