"""Agente de soporte con LangGraph: nodos, routing, grafo compilado, checkpoints, traces y su almacén.

El módulo RAG, el router y el modelo de los guardrails se sustituyen por dobles (sin Qdrant ni gateway LLM) y el servidor MCP,
por el de `mcp_double.py`; el grafo, el checkpointer y la base SQLite son los reales. La integración con el RAG y el servidor MCP
reales se graba con `scripts/record_agent_runs.py` y se evalúa en `tests/pipelines/test_agent_evals.py`.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import get_args

import httpx
import pytest
from app.agent import answers, nodes, service, trace_store
from app.agent.graph import AgentBuildError, build_graph, route_after_receive, route_after_retrieval
from app.agent.routing import RoutingError
from app.agent.service import AgentUnavailable, SupportAgent
from app.agent.tracing import RunStatus
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END

from tests.guardrails_double import make_guard
from tests.mcp_double import SETTINGS, McpDouble, answering, broken, over_the_api, refusing
from tests.memory_double import make_memory
from tests.test_agent_tools import INCIDENT

QUESTION = "¿Cuál es la ventana de devolución de Marca Ficticia?"
CHUNK = {
    "text": "Política de Devoluciones\n\nVentana de devolución estándar: 30 días desde la entrega.",
    "source_document": "returns-policy",
    "section": "Política de Devoluciones",
    "chunk_index": 1,
    "score": 0.73191,
}


class FakeRag:
    class RagError(RuntimeError):
        pass

    class RagConfigError(RagError):
        pass

    MAX_QUESTION_CHARS = 1000
    NO_CONTEXT_ANSWER = "No tengo información suficiente en la base de conocimiento."
    SOURCE_TITLES = {"returns-policy": "Política de Devoluciones"}

    def __init__(
        self, chunks=(CHUNK,), retrieve_error=None, generate_error=None, answer="Son 30 días desde la entrega."
    ):
        self.chunks = list(chunks)
        self.answer = answer
        # Los mensajes que recibiría el modelo de generación en cada llamada.
        self.messages: list[list[dict[str, str]]] = []
        self.retrieve_error = retrieve_error
        self.generate_error = generate_error
        self.calls: list[tuple] = []

    def retrieve(self, question):
        self.calls.append(("retrieve", question))
        if self.retrieve_error:
            raise self.retrieve_error
        return self.chunks

    def generate_answer(self, question, context, *, build):
        self.calls.append(("generate_answer", question, context))
        self.messages.append(build(question, context))
        if self.generate_error:
            raise self.generate_error
        return self.answer

    def query(self, question):
        raise AssertionError("El grafo no debe usar query(): volvería a recuperar")


def plan(documentation=False, query=None, incidents=(), inventory=(), missing=None, truncated=False):
    return {
        "documentation": documentation,
        "documentation_query": query,
        "incidents": list(incidents),
        "inventory": list(inventory),
        "missing": missing,
        "truncated": truncated,
    }


DOCUMENTATION = plan(documentation=True, query="subconsulta que no se usa")
INCIDENT_7 = plan(incidents=[{"incident_id": 7}])
MIXED = plan(documentation=True, query="¿Quién asume el coste?", incidents=[{"incident_id": 7}])


class NoRequests:
    def call(self, calls):
        raise AssertionError("Esta pregunta no debe consultar los gestores")


def make_agent(rag, decision=DOCUMENTATION, mcp=None, memory=None, guard=None):
    def router(question):
        if isinstance(decision, Exception):
            raise decision
        return decision

    return SupportAgent(
        rag, router=router, mcp=mcp or NoRequests(), memory=memory or make_memory(), guard=guard or make_guard()
    )


def _names(trace):
    return [node["node"] for node in trace["nodes"]]


def _ask(rag, question=QUESTION, decision=DOCUMENTATION, mcp=None):
    run = make_agent(rag, decision, mcp).ask(question)
    return run, trace_store.get_trace(run.trace_id)


# --- Nodos -------------------------------------------------------------------------------------------------------------


def test_receive_question_normalizes_and_resets_the_state():
    node = nodes.make_receive_question(FakeRag())
    stale = {"question": "  ¿Ventana?  ", "context": [CHUNK], "response": "antigua", "error": "retrieval_failed"}
    assert node(stale) == {
        "question": "¿Ventana?",
        "plan": None,
        "tool_results": [],
        "context": [],
        "response": None,
        "error": None,
    }


@pytest.mark.parametrize("question", ["", "  \n", None, 42, "x" * 1001])
def test_receive_question_rejects_invalid_input(question):
    assert nodes.make_receive_question(FakeRag())({"question": question})["error"] == "invalid_question"


def test_retrieve_context_calls_the_original_retrieve_once():
    rag = FakeRag()
    assert nodes.make_retrieve_context(rag)({"question": "q", "plan": DOCUMENTATION}) == {"context": [CHUNK]}
    assert rag.calls == [("retrieve", "q")]


def test_generate_response_uses_the_context_of_the_state_without_retrieving_again():
    rag = FakeRag()
    result = nodes.make_generate_response(rag)({"question": "q", "plan": DOCUMENTATION, "context": [CHUNK]})
    assert result == {"response": "Son 30 días desde la entrega."}
    assert rag.calls == [("generate_answer", "q", [CHUNK])]


# --- Routing -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "expected"),
    [({"error": None}, "guard_input"), ({"error": "invalid_question"}, "handle_invalid_question")],
)
def test_route_after_receive(state, expected):
    assert route_after_receive(state) == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"plan": DOCUMENTATION, "context": [CHUNK]}, "generate_response"),
        ({"plan": DOCUMENTATION, "context": []}, "no_context_response"),
        ({"plan": DOCUMENTATION, "context": [], "error": "retrieval_failed"}, END),
        ({"plan": MIXED, "context": [], "error": "retrieval_failed"}, "compose_response"),
    ],
)
def test_route_after_retrieval(state, expected):
    assert route_after_retrieval(state) == expected


# --- Grafo completo y su trace -----------------------------------------------------------------------------------------


def test_valid_question_runs_reception_retrieval_and_generation():
    rag = FakeRag()
    run, trace = _ask(rag, f"  {QUESTION}  ")
    assert (run.status, run.answer, run.error, run.trace_stored) == (
        "answered",
        "Son 30 días desde la entrega.",
        None,
        True,
    )
    assert [call[0] for call in rag.calls] == ["retrieve", "generate_answer"]
    assert rag.calls[0][1] == QUESTION
    assert _names(trace) == [
        "receive_question",
        "guard_input",
        "select_sources",
        "retrieve_context",
        "generate_response",
        "guard_output",
    ]
    assert [node["step"] for node in trace["nodes"]] == [1, 2, 3, 4, 5, 6]
    assert all(node["status"] == "ok" and node["duration_ms"] >= 0 for node in trace["nodes"])
    assert trace["routing"] == [
        {"from": "receive_question", "to": "guard_input"},
        {"from": "guard_input", "to": "select_sources"},
        {"from": "select_sources", "to": "retrieve_context"},
        {"from": "retrieve_context", "to": "generate_response"},
        {"from": "generate_response", "to": "guard_output"},
        {"from": "guard_output", "to": "END"},
    ]
    assert trace["decision"] == {"sources": ["documentation"], "missing": None, "truncated": False}
    assert trace["tools"] == []
    assert trace["retrieval"] == {
        "chunks": 1,
        "sources": [{"source_document": "returns-policy", "chunk_index": 1, "score": 0.7319}],
    }
    assert (trace["status"], trace["answer"], trace["error"]) == ("answered", run.answer, None)


@pytest.mark.parametrize("question", ["", "   "])
def test_empty_question_never_reaches_retrieval(question):
    rag = FakeRag()
    run, trace = _ask(rag, question)
    assert run.status == "invalid_question" and "pregunta válida" in run.answer
    assert rag.calls == []
    assert _names(trace) == ["receive_question", "handle_invalid_question"]
    assert trace["error"] == {"code": "invalid_question", "node": "receive_question"}
    assert trace["retrieval"] is None


def test_without_context_the_model_is_not_called():
    rag = FakeRag(chunks=[])
    run, trace = _ask(rag)
    assert (run.status, run.answer) == ("no_context", rag.NO_CONTEXT_ANSWER)
    assert [call[0] for call in rag.calls] == ["retrieve"]
    assert _names(trace)[-3:] == ["retrieve_context", "no_context_response", "guard_output"]
    assert trace["retrieval"] == {"chunks": 0, "sources": []}


@pytest.mark.parametrize(
    ("rag", "code", "node", "path"),
    [
        (
            FakeRag(retrieve_error=FakeRag.RagError("http://qdrant:6333")),
            "retrieval_failed",
            "retrieve_context",
            ["receive_question", "guard_input", "select_sources", "retrieve_context"],
        ),
        (
            FakeRag(retrieve_error=FakeRag.RagConfigError("GEEKS_LLM_API_KEY")),
            "not_configured",
            "retrieve_context",
            ["receive_question", "guard_input", "select_sources", "retrieve_context"],
        ),
        (
            FakeRag(generate_error=FakeRag.RagError("HTTP 500")),
            "generation_failed",
            "generate_response",
            ["receive_question", "guard_input", "select_sources", "retrieve_context", "generate_response"],
        ),
    ],
)
def test_expected_rag_failures_end_the_graph_and_stay_in_the_trace(rag, code, node, path):
    run, trace = _ask(rag)
    assert (run.status, run.error, run.answer) == ("error", code, None)
    assert _names(trace) == path
    assert trace["nodes"][-1]["status"] == "error"
    assert trace["error"] == {"code": code, "node": node}
    stored = json.dumps(trace)
    assert "qdrant" not in stored and "GEEKS" not in stored


# --- Datos operativos --------------------------------------------------------------------------------------------------


def test_an_incident_question_uses_the_tool_and_not_the_rag():
    rag = FakeRag()
    run, trace = _ask(rag, "¿Cómo va la incidencia 7?", INCIDENT_7, answering(INCIDENT))
    assert run.status == "answered" and "La incidencia 7 está **en curso**." in run.answer
    assert rag.calls == []
    assert _names(trace)[2:] == ["select_sources", "check_incidents", "compose_response", "guard_output"]
    assert trace["decision"]["sources"] == ["incidents"] and trace["retrieval"] is None
    (tool,) = trace["tools"]
    assert tool.pop("duration_ms") >= 0
    assert tool == {
        "step": 4,
        "tool": "incidents",
        "arguments": {"incident_id": 7},
        "outcome": "success",
        "error_code": None,
        "items": 1,
    }


def test_a_mixed_question_uses_both_sources_and_searches_by_the_type_of_the_incident():
    rag = FakeRag()
    run, trace = _ask(rag, "¿Quién paga y cómo va la 7?", MIXED, answering(INCIDENT))
    expected = "¿Quién asume el coste? (tipo de incidencia: paquete extraviado)"
    assert rag.calls == [("retrieve", expected), ("generate_answer", expected, [CHUNK])]
    assert run.status == "answered"
    assert run.answer.index("Según el gestor de incidencias") < run.answer.index("Según la documentación")
    assert "está **en curso**" in run.answer and "Son 30 días desde la entrega." in run.answer
    assert _names(trace)[3:-1] == ["check_incidents", "retrieve_context", "generate_response", "compose_response"]
    assert trace["decision"]["sources"] == ["incidents", "documentation"]


def test_incidents_and_stock_in_one_question(client):
    created = client.post(
        "/api/incidents",
        json={"title": "T", "description": "D", "category": "other", "origin": "internal", "branch": "central"},
    ).json()
    sku = {"name": "Producto", "sku": "ABC-1", "client_name": "Marca", "category": "fashion", "warehouse": "LA"}
    assert client.post("/inventory/products", json=sku).status_code == 201
    decision = plan(incidents=[{"incident_id": created["id"]}], inventory=[{"sku": "ABC-1"}])
    run, trace = _ask(FakeRag(), "¿?", decision, over_the_api(client).client())
    assert run.status == "answered"
    assert "está **abierta**" in run.answer and "Los Ángeles: **0 unidades**" in run.answer
    assert [(tool["step"], tool["tool"]) for tool in trace["tools"]] == [(4, "incidents"), (5, "inventory")]


@pytest.mark.parametrize(
    ("mcp", "outcome", "code", "status"),
    [
        (refusing("incident_not_found: x"), "not_found", "incident_not_found", "not_found"),
        (broken(httpx.ReadTimeout), "timeout", "mcp_timeout", "unavailable"),
        (broken(httpx.ConnectError), "connection_error", "mcp_unreachable", "unavailable"),
        (refusing("backend_error: x"), "http_error", "backend_error", "unavailable"),
        (broken(httpx.Response(403)), "authentication_error", "mcp_http_403", "unavailable"),
        (answering({}), "invalid_response", None, "unavailable"),
    ],
)
def test_without_confirmation_there_is_no_state_and_the_rag_does_not_replace_it(mcp, outcome, code, status):
    rag = FakeRag()
    run, trace = _ask(rag, "¿Cómo va la incidencia 7?", INCIDENT_7, mcp)
    assert (run.status, run.error, run.trace_stored) == (status, None, True)
    assert not any(label in run.answer for label in answers.STATUS_LABELS.values())
    assert rag.calls == []
    assert _names(trace)[-2:] == ["compose_response", "guard_output"]
    assert (trace["tools"][0]["outcome"], trace["tools"][0]["error_code"]) == (outcome, code)
    assert trace["nodes"][3]["status"] == ("ok" if outcome == "not_found" else "error")


def test_a_mixed_question_keeps_what_did_work():
    run, _ = _ask(FakeRag(), "¿?", MIXED, broken(httpx.ConnectError))
    assert run.status == "partial"
    assert "No he podido confirmar el estado de la incidencia 7" in run.answer
    assert "Son 30 días desde la entrega." in run.answer


@pytest.mark.parametrize(
    "rag", [FakeRag(retrieve_error=FakeRag.RagError("x")), FakeRag(generate_error=FakeRag.RagError("x"))]
)
def test_the_incident_is_not_lost_when_the_documentation_fails(rag):
    run, trace = _ask(rag, "¿?", MIXED, answering(INCIDENT))
    assert run.status == "partial"
    assert "está **en curso**" in run.answer and answers.DOCUMENTATION_UNAVAILABLE in run.answer
    assert trace["error"]["code"] in ("retrieval_failed", "generation_failed")


def test_missing_data_is_asked_for():
    rag = FakeRag()
    run, trace = _ask(rag, "¿Cómo va mi incidencia?", plan(missing="incident_id"))
    assert (run.status, run.answer) == ("needs_details", answers.ASK_INCIDENT)
    assert rag.calls == [] and _names(trace)[-2] == "ask_for_details"
    run, _ = _ask(rag, "¿?", plan(documentation=True, query="q", missing="incident_id"))
    assert run.status == "partial" and run.answer.endswith(answers.ASK_INCIDENT)


@pytest.mark.parametrize(
    ("error", "code"),
    [(RoutingError("x"), "routing_failed"), (FakeRag.RagConfigError("falta CLAVE"), "not_configured")],
)
def test_without_a_decision_no_source_is_used(error, code):
    rag = FakeRag()
    run, trace = _ask(rag, decision=error)
    assert (run.status, run.error, run.answer) == ("error", code, None)
    assert rag.calls == [] and trace["decision"] is None
    assert trace["error"] == {"code": code, "node": "select_sources"}


def test_the_credentials_and_free_text_never_reach_the_checkpoints_or_the_trace():
    double = McpDouble({"list_inventory_products": lambda arguments: {"total": 0, "products": []}})
    agent = make_agent(FakeRag(), plan(inventory=[{"product": "texto de la pregunta"}]), double.client())
    run = agent.ask("¿?")
    trace = json.dumps(trace_store.get_trace(run.trace_id), ensure_ascii=False)
    checkpoints = repr(agent.checkpoints(run.trace_id))
    (token,) = double.valid_tokens
    for secret in (token, SETTINGS.client_secret):
        assert secret not in trace and secret not in checkpoints
    assert "texto de la pregunta" not in trace
    run = make_agent(FakeRag(), INCIDENT_7, answering(INCIDENT)).ask("¿?")
    trace = json.dumps(trace_store.get_trace(run.trace_id), ensure_ascii=False)
    assert "Persona Ficticia" not in trace and "Texto libre" not in trace


def test_unexpected_exception_is_raised_but_its_trace_is_stored():
    with pytest.raises(KeyError):
        make_agent(FakeRag(retrieve_error=KeyError("dato interno"))).ask(QUESTION)
    (trace,) = trace_store.latest_traces()
    assert trace["status"] == "error"
    assert trace["error"] == {"code": "unexpected_error", "node": "retrieve_context", "type": "KeyError"}
    assert trace["routing"][-1] == {"from": "select_sources", "to": "retrieve_context"}
    assert "dato interno" not in json.dumps(trace)


def test_the_trace_has_neither_the_question_nor_the_text_of_the_chunks():
    _, trace = _ask(FakeRag())
    stored = json.dumps(trace, ensure_ascii=False)
    assert "Marca Ficticia" not in stored
    assert "Política de Devoluciones" not in stored
    assert trace["question"]["chars"] == len(QUESTION)
    assert re.fullmatch(r"[0-9a-f]{16}", trace["question"]["sha256"])


def test_an_answer_is_not_lost_when_the_trace_cannot_be_stored(monkeypatch):
    def fail(trace):
        raise trace_store.TraceStorageError("UndefinedTable (SQLSTATE 42P01)")

    monkeypatch.setattr(service, "save_trace", fail)
    run = make_agent(FakeRag()).ask(QUESTION)
    assert (run.status, run.trace_stored) == ("answered", False)


# --- Compilación y checkpoints -----------------------------------------------------------------------------------------


def test_a_broken_graph_fails_with_a_clear_error(monkeypatch):
    monkeypatch.setattr(nodes, "make_generate_response", lambda rag: None)
    with pytest.raises(AgentBuildError, match="No se ha podido construir el grafo"):
        build_graph(FakeRag(), lambda question: DOCUMENTATION, NoRequests(), InMemorySaver(), make_memory(), make_guard())


def test_each_transition_leaves_an_inspectable_checkpoint():
    agent = make_agent(FakeRag())
    run = agent.ask(QUESTION)
    snapshots = agent.checkpoints(run.trace_id)
    assert [snapshot.next for snapshot in snapshots] == [
        ("__start__",),
        ("receive_question",),
        ("guard_input",),
        ("select_sources",),
        ("retrieve_context",),
        ("generate_response",),
        ("guard_output",),
        (),
    ]
    assert "guard" not in snapshots[2].values and snapshots[3].values["guard"]["category"] == "DOMAIN"
    assert snapshots[4].values["context"] == []
    assert snapshots[5].values["context"] == [CHUNK]
    assert snapshots[-1].values == {
        "question": QUESTION,
        "plan": DOCUMENTATION,
        "tool_results": [],
        "context": [CHUNK],
        "response": run.answer,
        "error": None,
        "guard": {
            "category": "DOMAIN",
            "rule": "support",
            "decided_by": "model",
            "replaced": False,
            "events": [],
        },
    }


def test_checkpoints_in_memory_are_bounded(monkeypatch):
    monkeypatch.setattr(service, "MAX_THREADS_IN_MEMORY", 2)
    agent = make_agent(FakeRag())
    runs = [agent.ask(QUESTION) for _ in range(3)]
    assert [bool(agent.checkpoints(run.trace_id)) for run in runs] == [False, True, True]
    assert trace_store.get_trace(runs[0].trace_id) is not None  # el trace sí es duradero


def test_simultaneous_questions_do_not_mix():
    agent = make_agent(FakeRag())
    questions = [f"Pregunta {'x' * n}" for n in range(1, 21)]
    with ThreadPoolExecutor(8) as pool:
        runs = list(pool.map(agent.ask, questions))
    assert all(run.trace_stored for run in runs)
    for question, run in zip(questions, runs, strict=True):
        assert agent.checkpoints(run.trace_id)[-1].values["question"] == question
        assert trace_store.get_trace(run.trace_id)["question"]["chars"] == len(question)


def test_the_graph_is_compiled_once_per_process(monkeypatch):
    loads = []
    monkeypatch.setattr(service, "_agent", None)
    monkeypatch.setattr(service, "load_rag_pipeline", lambda: loads.append(1) or FakeRag())
    assert service.get_agent() is service.get_agent()
    assert len(loads) == 1


def test_without_the_rag_pipeline_the_api_starts_without_agent(monkeypatch):
    monkeypatch.setattr(service, "_agent", None)
    monkeypatch.setattr(service, "load_rag_pipeline", lambda: None)
    service.init_agent()
    with pytest.raises(AgentUnavailable):
        service.get_agent()


# --- Almacén de traces -------------------------------------------------------------------------------------------------


def test_latest_traces_are_sorted_and_limited():
    agent = make_agent(FakeRag())
    ids = [agent.ask(QUESTION).trace_id for _ in range(3)]
    started = {trace["trace_id"]: trace["started_at"] for trace in trace_store.latest_traces()}
    assert set(started) == set(ids)
    assert list(started.values()) == sorted(started.values(), reverse=True)
    assert len(trace_store.latest_traces(limit=2)) == 2


@pytest.mark.parametrize("trace_id", ["no-es-un-uuid", "00000000-0000-4000-8000-000000000000"])
def test_unknown_trace_is_none(trace_id):
    assert trace_store.get_trace(trace_id) is None


def test_console_lists_and_shows_traces(capsys):
    run = make_agent(FakeRag()).ask(QUESTION)
    assert trace_store.main([]) == 0
    assert "guard_input > select_sources > retrieve_context > generate_response > guard_output" in capsys.readouterr().out
    assert trace_store.main([run.trace_id]) == 0
    assert json.loads(capsys.readouterr().out)["trace_id"] == run.trace_id
    assert trace_store.main(["no-existe"]) == 1


def test_migration_has_the_same_columns_as_the_table():
    sql = (Path(__file__).parents[1] / trace_store.MIGRATION_FILE).read_text(encoding="utf-8")
    body = sql.split("create table if not exists public.agent_traces (")[1].split("constraint")[0]
    assert re.findall(r"^\s+(\w+)\s", body, flags=re.M) == [c.name for c in trace_store.agent_traces.columns]


def test_postgres_accepts_every_status_of_a_run():
    """La restricción vive solo en PostgreSQL: sin la migración al día, SQLite no avisaría del fallo."""
    sql = (Path(__file__).parents[1] / trace_store.STATUS_MIGRATION_FILE).read_text(encoding="utf-8")
    allowed = re.search(r"check \(status in \((.*?)\)\)", sql, flags=re.S).group(1)
    assert set(re.findall(r"'(\w+)'", allowed)) == set(get_args(RunStatus))
