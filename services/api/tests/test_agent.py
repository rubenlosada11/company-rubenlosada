"""Agente de soporte con LangGraph: nodos, routing, grafo compilado, checkpoints, traces y su almacén.

El módulo RAG se sustituye por un doble que registra las llamadas (sin Qdrant ni gateway LLM); el grafo, el
checkpointer y la base SQLite son los reales. La integración con el RAG real se graba con
`scripts/record_agent_runs.py` y se evalúa en `tests/pipelines/test_agent_evals.py`.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from app.agent import nodes, service, trace_store
from app.agent.graph import AgentBuildError, build_graph, route_after_receive, route_after_retrieval
from app.agent.service import AgentUnavailable, SupportAgent
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END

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

    def __init__(self, chunks=(CHUNK,), retrieve_error=None, generate_error=None):
        self.chunks = list(chunks)
        self.retrieve_error = retrieve_error
        self.generate_error = generate_error
        self.calls: list[tuple] = []

    def retrieve(self, question):
        self.calls.append(("retrieve", question))
        if self.retrieve_error:
            raise self.retrieve_error
        return self.chunks

    def generate_answer(self, question, context):
        self.calls.append(("generate_answer", question, context))
        if self.generate_error:
            raise self.generate_error
        return "Son 30 días desde la entrega."

    def query(self, question):
        raise AssertionError("El grafo no debe usar query(): volvería a recuperar")


def _names(trace):
    return [node["node"] for node in trace["nodes"]]


def _ask(rag, question=QUESTION):
    run = SupportAgent(rag).ask(question)
    return run, trace_store.get_trace(run.trace_id)


# --- Nodos -------------------------------------------------------------------------------------------------------------


def test_receive_question_normalizes_and_resets_the_state():
    node = nodes.make_receive_question(FakeRag())
    stale = {"question": "  ¿Ventana?  ", "context": [CHUNK], "response": "antigua", "error": "retrieval_failed"}
    assert node(stale) == {"question": "¿Ventana?", "context": [], "response": None, "error": None}


@pytest.mark.parametrize("question", ["", "  \n", None, 42, "x" * 1001])
def test_receive_question_rejects_invalid_input(question):
    assert nodes.make_receive_question(FakeRag())({"question": question})["error"] == "invalid_question"


def test_retrieve_context_calls_the_original_retrieve_once():
    rag = FakeRag()
    assert nodes.make_retrieve_context(rag)({"question": "q"}) == {"context": [CHUNK]}
    assert rag.calls == [("retrieve", "q")]


def test_generate_response_uses_the_context_of_the_state_without_retrieving_again():
    rag = FakeRag()
    result = nodes.make_generate_response(rag)({"question": "q", "context": [CHUNK]})
    assert result == {"response": "Son 30 días desde la entrega."}
    assert rag.calls == [("generate_answer", "q", [CHUNK])]


# --- Routing -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "expected"),
    [({"error": None}, "retrieve_context"), ({"error": "invalid_question"}, "handle_invalid_question")],
)
def test_route_after_receive(state, expected):
    assert route_after_receive(state) == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"context": [CHUNK]}, "generate_response"),
        ({"context": []}, "no_context_response"),
        ({"context": [], "error": "retrieval_failed"}, END),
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
    assert _names(trace) == ["receive_question", "retrieve_context", "generate_response"]
    assert [node["step"] for node in trace["nodes"]] == [1, 2, 3]
    assert all(node["status"] == "ok" and node["duration_ms"] >= 0 for node in trace["nodes"])
    assert trace["routing"] == [
        {"from": "receive_question", "to": "retrieve_context"},
        {"from": "retrieve_context", "to": "generate_response"},
    ]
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
    assert _names(trace) == ["receive_question", "retrieve_context", "no_context_response"]
    assert trace["retrieval"] == {"chunks": 0, "sources": []}


@pytest.mark.parametrize(
    ("rag", "code", "node", "path"),
    [
        (
            FakeRag(retrieve_error=FakeRag.RagError("http://qdrant:6333")),
            "retrieval_failed",
            "retrieve_context",
            ["receive_question", "retrieve_context"],
        ),
        (
            FakeRag(retrieve_error=FakeRag.RagConfigError("GEEKS_LLM_API_KEY")),
            "not_configured",
            "retrieve_context",
            ["receive_question", "retrieve_context"],
        ),
        (
            FakeRag(generate_error=FakeRag.RagError("HTTP 500")),
            "generation_failed",
            "generate_response",
            ["receive_question", "retrieve_context", "generate_response"],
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


def test_unexpected_exception_is_raised_but_its_trace_is_stored():
    with pytest.raises(KeyError):
        SupportAgent(FakeRag(retrieve_error=KeyError("dato interno"))).ask(QUESTION)
    (trace,) = trace_store.latest_traces()
    assert trace["status"] == "error"
    assert trace["error"] == {"code": "unexpected_error", "node": "retrieve_context", "type": "KeyError"}
    assert trace["routing"] == [{"from": "receive_question", "to": "retrieve_context"}]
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
    run = SupportAgent(FakeRag()).ask(QUESTION)
    assert (run.status, run.trace_stored) == ("answered", False)


# --- Compilación y checkpoints -----------------------------------------------------------------------------------------


def test_a_broken_graph_fails_with_a_clear_error(monkeypatch):
    monkeypatch.setattr(nodes, "make_generate_response", lambda rag: None)
    with pytest.raises(AgentBuildError, match="No se ha podido construir el grafo"):
        build_graph(FakeRag(), InMemorySaver())


def test_each_transition_leaves_an_inspectable_checkpoint():
    agent = SupportAgent(FakeRag())
    run = agent.ask(QUESTION)
    snapshots = agent.checkpoints(run.trace_id)
    assert [snapshot.next for snapshot in snapshots] == [
        ("__start__",),
        ("receive_question",),
        ("retrieve_context",),
        ("generate_response",),
        (),
    ]
    assert snapshots[2].values["context"] == []
    assert snapshots[3].values["context"] == [CHUNK]
    assert snapshots[-1].values == {
        "question": QUESTION,
        "context": [CHUNK],
        "response": run.answer,
        "error": None,
    }


def test_checkpoints_in_memory_are_bounded(monkeypatch):
    monkeypatch.setattr(service, "MAX_THREADS_IN_MEMORY", 2)
    agent = SupportAgent(FakeRag())
    runs = [agent.ask(QUESTION) for _ in range(3)]
    assert [bool(agent.checkpoints(run.trace_id)) for run in runs] == [False, True, True]
    assert trace_store.get_trace(runs[0].trace_id) is not None  # el trace sí es duradero


def test_simultaneous_questions_do_not_mix():
    agent = SupportAgent(FakeRag())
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
    agent = SupportAgent(FakeRag())
    ids = [agent.ask(QUESTION).trace_id for _ in range(3)]
    started = {trace["trace_id"]: trace["started_at"] for trace in trace_store.latest_traces()}
    assert set(started) == set(ids)
    assert list(started.values()) == sorted(started.values(), reverse=True)
    assert len(trace_store.latest_traces(limit=2)) == 2


@pytest.mark.parametrize("trace_id", ["no-es-un-uuid", "00000000-0000-4000-8000-000000000000"])
def test_unknown_trace_is_none(trace_id):
    assert trace_store.get_trace(trace_id) is None


def test_console_lists_and_shows_traces(capsys):
    run = SupportAgent(FakeRag()).ask(QUESTION)
    assert trace_store.main([]) == 0
    assert "receive_question > retrieve_context > generate_response" in capsys.readouterr().out
    assert trace_store.main([run.trace_id]) == 0
    assert json.loads(capsys.readouterr().out)["trace_id"] == run.trace_id
    assert trace_store.main(["no-existe"]) == 1


def test_migration_has_the_same_columns_as_the_table():
    sql = (Path(__file__).parents[1] / trace_store.MIGRATION_FILE).read_text(encoding="utf-8")
    body = sql.split("create table if not exists public.agent_traces (")[1].split("constraint")[0]
    assert re.findall(r"^\s+(\w+)\s", body, flags=re.M) == [c.name for c in trace_store.agent_traces.columns]
