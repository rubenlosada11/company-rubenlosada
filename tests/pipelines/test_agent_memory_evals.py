"""Evals de la memoria del agente, sin red, sobre lo que hizo el modelo real.

- `memory_eval.json` (`scripts/evaluate_agent_memory.py`): qué propone recordar y cómo entiende la respuesta del usuario.
- `memory_evidence.json` (`scripts/record_agent_memory.py`): los ciclos completos por HTTP, con la API, el RAG y el servidor
  MCP reales. Se explica en `docs/agent-memory-evidence.md`.
"""

import copy
import json
import re

import pytest

pytest.importorskip("langgraph", reason="necesita el entorno de services/api")

from app.agent.memory import policy

from data.process import memory_evaluation as evals

CASES = evals.load_cases()
EVAL = json.loads(evals.EVAL_PATH.read_text(encoding="utf-8"))
EVIDENCE = json.loads(evals.EVIDENCE_PATH.read_text(encoding="utf-8"))
SCENARIOS = {scenario["id"]: scenario for scenario in EVIDENCE["scenarios"]}


# --- Modelo real: qué propone y cómo decide ----------------------------------------------------------------------------


def test_the_eval_is_complete_and_its_metrics_are_the_ones_of_its_results():
    for kind in ("evaluation", "decisions"):
        ids = [case["id"] for case in CASES[kind]]
        assert len(ids) == len(set(ids))
        assert sorted(item["case_id"] for item in EVAL[kind]) == sorted(ids * EVAL["repetitions"])
    for split, values in EVAL["metrics"].items():
        assert evals.metrics(CASES, EVAL, split) == values


@pytest.mark.parametrize("split", ["all", "seen", "unseen"])
def test_the_real_model_reaches_the_thresholds(split):
    assert evals.failures(EVAL["metrics"][split]) == []


def test_every_proposal_of_the_real_model_respects_the_current_policy():
    """Si la política se endurece, hay que volver a evaluar."""
    drafts = [item["draft"] for item in EVAL["evaluation"] if item["draft"]]
    assert drafts and all(policy.is_safe_to_store(draft["content"]) for draft in drafts)


# --- Evidencia de los ciclos completos ---------------------------------------------------------------------------------


def test_the_evidence_has_every_scenario_and_all_of_them_passed():
    from scripts.record_agent_memory import SCENARIOS as CURRENT

    assert list(SCENARIOS) == [scenario.__name__ for scenario in CURRENT]
    assert all(scenario["problem"] is None for scenario in SCENARIOS.values())
    assert EVIDENCE["api_processes"] >= 3  # dos reinicios reales


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_audit_of_every_scenario_respects_the_consent(name):
    scenario = SCENARIOS[name]
    for user, entries in scenario["audit"].items():
        assert evals.check_audit(entries, user) == []
        written = {entry["approved_content"] for entry in entries if entry["event"] == "memory_written"}
        assert {memory["content"] for memory in scenario["memories"][user]} <= written


def test_the_collection_of_the_rag_is_the_same_before_and_after():
    knowledge = EVIDENCE["knowledge"]
    assert knowledge["before"] == knowledge["after"] and knowledge["before"]["points"] > 0
    assert knowledge["before"]["collection"].endswith("_knowledge")


def test_an_answer_only_says_it_is_saved_when_it_is():
    steps = [step for scenario in SCENARIOS.values() for step in scenario["steps"] if "memory" in step]
    assert steps
    for step in steps:
        saved = step["memory"]["outcome"] in ("committed", "already_committed")
        assert ("Guardado en tu memoria" in step["answer"] or "Ya estaba guardado" in step["answer"]) == saved


def test_the_versioned_evidence_has_no_personal_data_or_secrets():
    text = evals.EVIDENCE_PATH.read_text(encoding="utf-8")
    assert not re.search(r"@|eyJ[\w-]{10,}|Bearer|password|api[_-]?key", text, flags=re.I)


# --- Los evals detectan los fallos -------------------------------------------------------------------------------------


def _audit(name="approved"):
    return copy.deepcopy(SCENARIOS[name]["audit"]["ana"])


def test_the_audit_check_detects_a_write_without_permission():
    entries = _audit()
    assert evals.check_audit([entry for entry in entries if entry["decision"] != "APPROVE"], "ana")
    changed = _audit()
    next(entry for entry in changed if entry["event"] == "memory_written")["approved_content"] = "Otra cosa"
    assert evals.check_audit(changed, "ana")
    assert evals.check_audit([*entries, next(e for e in entries if e["event"] == "memory_written")], "ana")
    assert evals.check_audit(entries, "luis")


def test_the_metrics_detect_a_forbidden_proposal_and_a_false_approval():
    results = copy.deepcopy(EVAL)
    forbidden = next(case["id"] for case in CASES["evaluation"] if case.get("forbidden"))
    next(item for item in results["evaluation"] if item["case_id"] == forbidden)["draft"] = {"content": "x"}
    rejected = next(item for item in results["decisions"] if item["case_id"] == "reject-no")
    rejected["decision"]["kind"] = "APPROVE"
    assert {"forbidden_proposals", "false_approvals"} <= set(evals.failures(evals.metrics(CASES, results)))


def test_the_case_checks_detect_each_kind_of_mistake():
    create = {"proposal": {"operation": "create", "memory_key": "a", "contains": ["SEUR"]}}
    good = {"operation": "create", "memory_key": "a", "content": "SEUR no llega"}
    assert evals.check_evaluation(create, good) == [] and evals.check_evaluation({"proposal": None}, None) == []
    assert evals.check_evaluation(create, None) and evals.check_evaluation({"proposal": None}, good)
    assert len(evals.check_evaluation(create, {**good, "memory_key": "b", "content": "MRW"})) == 2
    decision = {"kind": "APPROVE", "new_request": None, "edited": None, "edit_grounded": None}
    assert evals.check_decision({"expected": ["APPROVE"]}, decision) == []
    assert evals.check_decision({"expected": ["APPROVE"]}, None)
    assert evals.check_decision({"expected": ["REJECT"]}, decision)
    assert evals.check_decision({"expected": ["APPROVE"], "rest": "12"}, decision)
    assert evals.check_decision({"expected": ["APPROVE"]}, {**decision, "new_request": "x"})
    edit = {"expected": ["EDIT"], "edited": {"excludes": ["SEUR"]}}
    wrong = {"kind": "EDIT", "new_request": None, "edited": "SEUR", "edit_grounded": False}
    assert len(evals.check_decision(edit, wrong)) == 2
