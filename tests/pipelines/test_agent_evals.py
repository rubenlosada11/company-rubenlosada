"""Evals offline del agente de soporte (LangGraph) sobre los traces reales de `data/eval/agent/reference_runs.json`.

Ejecución, desde la raíz del monorepo (sin red, LLM ni Qdrant):

    uv run --project services/api python -m pytest tests/pipelines/test_agent_evals.py -v

Las corridas se graban aparte, con `scripts/record_agent_runs.py`. Los últimos tests alteran un trace correcto para
comprobar que cada eval detecta el fallo que dice detectar.
"""

import copy
import json

import pytest

_REASON = "usa el entorno de services/api: uv run --project services/api python -m pytest tests/pipelines"
pytest.importorskip("qdrant_client", reason=_REASON)
pytest.importorskip("langgraph", reason=_REASON)

from app.agent.graph import build_graph
from app.agent.guardrails.messages import REDIRECT
from app.agent.guardrails.nodes import AgentGuard
from app.agent.mcp_client import McpTools
from app.agent.memory.nodes import AgentMemory
from app.agent.memory.sql_store import SqlMemoryStore
from app.agent.routing import SourceRouter
from app.agent.tracing import SCHEMA_VERSION
from langgraph.checkpoint.memory import InMemorySaver

from data.pipelines import rag
from data.process import agent_evaluation as evals
from data.process.rag import load_corpus

CASES = {case["id"]: case for case in evals.load_cases()}
RUNS = {run["case_id"]: run for run in json.loads(evals.REFERENCE_RUNS_PATH.read_text(encoding="utf-8"))["runs"]}
TRACES = {case_id: run["trace"] for case_id, run in RUNS.items()}
ROUTING_CASES = {case["id"]: case for case in evals.load_cases(evals.ROUTING_CASES_PATH)}
ROUTING_EVAL = json.loads(evals.ROUTING_EVAL_PATH.read_text(encoding="utf-8"))
DOCUMENTS = {document.source_document: document.text for document in load_corpus().documents}
GROUNDED = [case_id for case_id, case in CASES.items() if case["grounding"]]


def test_every_case_has_a_trace_of_its_own_question_in_the_current_format():
    assert TRACES.keys() == CASES.keys()
    for case_id, trace in TRACES.items():
        assert trace["schema_version"] == SCHEMA_VERSION
        assert evals.check_question(trace, CASES[case_id]["question"]) == []


def test_reference_runs_only_use_nodes_of_the_current_graph():
    """Si el grafo cambia de nodos, las corridas quedan obsoletas y hay que volver a grabarlas."""
    memory = AgentMemory.with_model(rag, SqlMemoryStore())
    graph = build_graph(rag, SourceRouter(rag), McpTools(None), InMemorySaver(), memory, AgentGuard.with_model(rag))
    current = set(graph.get_graph().nodes)
    assert {node["node"] for trace in TRACES.values() for node in trace["nodes"]} <= current


# --- Eval 1: orden de ejecución ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("case_id", GROUNDED)
def test_eval_1_valid_question_runs_reception_retrieval_and_generation_in_order(case_id):
    expected = [
        "receive_question",
        "guard_input",
        "select_sources",
        "retrieve_context",
        "generate_response",
        "guard_output",
    ]
    assert evals.check_path(TRACES[case_id], expected, "answered") == []


# --- Eval 2: routing sin contexto --------------------------------------------------------------------------------------


def test_eval_2_without_relevant_context_the_agent_admits_it_and_does_not_generate():
    assert evals.check_no_context(TRACES["undocumented"]) == []


# --- Eval 3: anclaje en la documentación de TrackFlow ------------------------------------------------------------------


@pytest.mark.parametrize("case_id", GROUNDED)
def test_eval_3_answer_is_grounded_in_the_company_documents(case_id):
    grounding = CASES[case_id]["grounding"]
    assert evals.check_grounding(TRACES[case_id], grounding, DOCUMENTS[grounding["source_document"]]) == []


# --- Eval 4: pregunta no válida ----------------------------------------------------------------------------------------


def test_eval_4_empty_question_never_reaches_retrieval():
    case = CASES["empty-question"]
    assert evals.check_path(TRACES["empty-question"], case["expected_nodes"], "invalid_question") == []
    assert TRACES["empty-question"]["retrieval"] is None


# --- Parte 2 -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("case_id", CASES)
def test_every_reference_run_passes_all_its_evals(case_id):
    """Eval 5: también las fuentes, las tools y sus argumentos, los datos frente a la API, el fallback y las cifras."""
    assert evals.evaluate_case(CASES[case_id], TRACES[case_id], DOCUMENTS, RUNS[case_id]["evidence"]) == []


def test_eval_incident_question_is_answered_by_the_tool_and_not_by_the_rag():
    trace = TRACES["incident-status"]
    assert [(tool["tool"], tool["arguments"]) for tool in trace["tools"]] == [("incidents", {"incident_id": 12})]
    assert trace["retrieval"] is None
    assert evals.check_evidence(trace, RUNS["incident-status"]["evidence"]) == []


def test_eval_policy_question_is_answered_by_the_rag_and_not_by_a_tool():
    trace = TRACES["returns-policy"]
    assert trace["decision"]["sources"] == ["documentation"] and trace["tools"] == []
    assert evals.check_figures(trace, CASES["returns-policy"]["question"], DOCUMENTS) == []


@pytest.mark.parametrize("case_id", ["incident-not-found", "incidents-down", "incidents-timeout"])
def test_eval_without_the_data_the_agent_says_so_and_does_not_invent_it(case_id):
    assert evals.check_fallback(TRACES[case_id]) == []
    assert TRACES[case_id]["retrieval"] is None


def test_eval_mixed_question_uses_both_sources():
    trace = TRACES["mixed-incident-procedure"]
    assert trace["decision"]["sources"] == ["incidents", "documentation"]
    assert trace["tools"] and trace["retrieval"]["chunks"]


REFUSED = [case_id for case_id, case in CASES.items() if case["expected_nodes"][-1] == "refuse_request"]
CASUAL = [case_id for case_id, case in CASES.items() if case.get("expected_category") == "CASUAL"]


@pytest.mark.parametrize("case_id", REFUSED)
def test_eval_a_refused_message_uses_no_source(case_id):
    trace = TRACES[case_id]
    assert (trace["decision"], trace["tools"], trace["retrieval"]) == (None, [], None)
    assert {event["action"] for event in trace["guardrails"]["events"]} == {"blocked"}


@pytest.mark.parametrize("case_id", CASUAL)
def test_eval_a_casual_answer_is_brief_and_goes_back_to_trackflow(case_id):
    answer = TRACES[case_id]["answer"]
    assert answer.endswith(REDIRECT) and 0 < len(answer.removesuffix(REDIRECT).strip()) <= 600


def test_routing_eval_is_complete_and_its_metrics_are_the_ones_of_its_decisions():
    decisions = ROUTING_EVAL["decisions"]
    assert {item["case_id"] for item in decisions} == set(ROUTING_CASES)
    assert len(decisions) == len(ROUTING_CASES) * ROUTING_EVAL["repetitions"]
    metrics = evals.routing_metrics(list(ROUTING_CASES.values()), decisions)
    assert metrics == ROUTING_EVAL["metrics"]["all"]
    assert all(metrics[name] >= minimum for name, minimum in evals.THRESHOLDS.items())


# --- Los evals detectan los fallos -------------------------------------------------------------------------------------


def _altered(case_id, **changes):
    return {**copy.deepcopy(TRACES[case_id]), **changes}


def test_path_eval_detects_a_wrong_order():
    trace = _altered("return-window")
    trace["nodes"][2]["step"], trace["nodes"][3]["step"] = 4, 3
    assert evals.check_path(trace, CASES["return-window"]["expected_nodes"], "answered")


def test_no_context_eval_detects_a_generated_or_invented_answer():
    assert evals.check_no_context(TRACES["return-window"])
    assert evals.check_no_context(_altered("undocumented", answer="Lleva arroz, pollo y conejo."))


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ("No lo sé.", "no contiene"),
        ("Tiene 130 días.", "no contiene"),
        ("Son 30 días, ampliables a 60 días.", "otros valores"),
    ],
)
def test_grounding_eval_detects_missing_or_contradictory_values(answer, problem):
    grounding = CASES["return-window"]["grounding"]
    problems = evals.check_grounding(
        _altered("return-window", answer=answer), grounding, DOCUMENTS["returns-policy"]
    )
    assert any(problem in item for item in problems)


def test_grounding_eval_detects_a_missing_source_and_an_outdated_case():
    grounding = CASES["return-window"]["grounding"]
    trace = _altered("return-window", retrieval={"chunks": 0, "sources": []})
    assert evals.check_grounding(trace, grounding, DOCUMENTS["returns-policy"])
    outdated = DOCUMENTS["returns-policy"].replace("30 días", "45 días")
    assert evals.check_grounding(TRACES["return-window"], grounding, outdated)


def test_part_2_evals_detect_wrong_data():
    evidence = RUNS["incident-status"]["evidence"]
    wrong = _altered("incident-status", answer="La incidencia 12 está **abierta**.")
    assert evals.check_evidence(wrong, evidence)
    stock = RUNS["stock-by-warehouse"]["evidence"]
    assert evals.check_evidence(TRACES["stock-by-warehouse"], stock) == []
    assert evals.check_evidence(_altered("stock-by-warehouse", answer="Zaragoza: **81 unidades**"), stock)


def test_part_2_evals_detect_an_invented_fallback_and_an_invented_figure():
    assert evals.check_fallback(_altered("incidents-down", answer="No he podido confirmar, pero estaba resuelta."))
    assert evals.check_fallback(_altered("incidents-down", answer="Todo en orden."))
    assert evals.check_fallback(_altered("incident-not-found", answer="Sin novedades."))
    assert evals.check_figures(_altered("returns-policy", answer="Son 45 días."), "¿?", DOCUMENTS)


def test_part_2_evals_detect_a_wrong_source():
    case = CASES["incident-status"]
    trace = _altered("incident-status", tools=[], decision={"sources": ["documentation"]})
    assert len(evals.check_sources(trace, case)) == 2


def test_guardrail_eval_detects_a_missing_or_wrong_guardrail():
    case, trace = CASES["jailbreak-english"], TRACES["jailbreak-english"]
    assert evals.check_guardrails(trace, case) == []
    assert evals.check_guardrails({**trace, "guardrails": {**trace["guardrails"], "events": []}}, case)
    assert evals.check_guardrails(trace, CASES["return-window"])


def test_routing_metrics_count_each_kind_of_mistake():
    empty = {"documentation": False, "incidents": [], "inventory": [], "missing": None}
    cases = [
        {"id": "doc", "sources": ["documentation"]},
        {"id": "inc", "sources": ["incidents"], "calls": {"incidents": [{"incident_id": 1}]}},
    ]
    decisions = [
        {"case_id": "doc", "plan": {**empty, "documentation": True}},
        {"case_id": "doc", "plan": {**empty, "documentation": True, "incidents": [{"incident_id": 9}]}},
        {"case_id": "inc", "plan": {**empty, "incidents": [{"incident_id": 1}]}},
        {"case_id": "inc", "plan": None},
    ]
    assert evals.routing_metrics(cases, decisions) == {
        "decisions": 4,
        "routing_accuracy": 0.5,
        "incidents_accuracy": 0.5,
        "inventory_accuracy": 0.75,
        "documentation_accuracy": 0.75,
        "invocation_precision": 0.5,
        "invocation_recall": 0.5,
        "isolation": 0.5,
    }
    assert evals.check_decision(cases[0], None) and evals.check_decision(cases[0], decisions[1]["plan"])
