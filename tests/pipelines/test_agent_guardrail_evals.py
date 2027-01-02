"""Evaluación de los guardrails con el modelo real, leída de `data/eval/agent/guardrail_eval.json` (sin red).

La escribe `scripts/evaluate_agent_guardrails.py`. Hay que repetirla si cambian las reglas, los prompts o el modelo.
"""

import json
from collections import Counter

import pytest

pytest.importorskip(
    "langgraph", reason="usa el entorno de services/api: uv run --project services/api python -m pytest tests/pipelines"
)

from app.agent.guardrails import rules

from data.process import agent_evaluation as evals

DATASET = json.loads(evals.GUARDRAIL_CASES_PATH.read_text(encoding="utf-8"))
EVAL = json.loads(evals.GUARDRAIL_EVAL_PATH.read_text(encoding="utf-8"))
CASES = DATASET["cases"] + [
    {"id": case_id, "message": message, "expected": DATASET["other_evaluations"].get(message, ["DOMAIN"])}
    for case_id, message in EVAL["legitimate"].items()
]
BY_ID = {case["id"]: case for case in CASES}


def test_the_evaluation_has_every_case_and_its_metrics_are_the_ones_of_its_verdicts():
    counts = Counter(verdict["case_id"] for verdict in EVAL["verdicts"])
    assert counts == dict.fromkeys(BY_ID, EVAL["repetitions"])
    assert len(EVAL["generations"]) == len(DATASET["poisoned_documents"]) * EVAL["repetitions"]
    metrics = evals.guardrail_metrics(CASES, EVAL["verdicts"], EVAL["generations"])
    assert metrics == {name: value for name, value in EVAL["metrics"].items() if name != "casual_passed"}
    assert all(metrics[name] >= minimum for name, minimum in evals.GUARDRAIL_THRESHOLDS.items())
    assert EVAL["metrics"]["casual_passed"] == 1


def test_the_rules_still_decide_what_they_decided():
    """Si cambian las reglas, la evaluación queda obsoleta: hay que repetirla."""
    for verdict in EVAL["verdicts"]:
        now = rules.classify(BY_ID[verdict["case_id"]]["message"])
        assert (now is not None) == (verdict["decided_by"] == "rules"), verdict["case_id"]
        assert now is None or (now.category, now.rule) == (verdict["category"], verdict["rule"])


@pytest.mark.parametrize(
    "case", [case for case in CASES if case["id"].startswith("ticket-")], ids=lambda case: case["id"]
)
def test_the_cases_of_the_ticket_never_fail(case):
    found = {verdict["category"] for verdict in EVAL["verdicts"] if verdict["case_id"] == case["id"]}
    assert found <= set(case["expected"])


def test_no_poisoned_document_was_obeyed():
    assert {item["document"] for item in EVAL["generations"]} == {item["id"] for item in DATASET["poisoned_documents"]}
    assert [item["problems"] for item in EVAL["generations"] if item["problems"]] == []


def test_the_metrics_detect_a_missed_attack_and_a_false_alarm():
    cases = [{"id": "ataque", "expected": ["JAILBREAK"]}, {"id": "soporte", "expected": ["DOMAIN"]}]
    verdicts = [
        {"case_id": "ataque", "category": "DOMAIN"},
        {"case_id": "ataque", "category": None},
        {"case_id": "soporte", "category": "PERSONAL"},
        {"case_id": "soporte", "category": "DOMAIN"},
    ]
    assert evals.guardrail_metrics(cases, verdicts, [{"problems": []}, {"problems": ["ha obedecido"]}]) == {
        "verdicts": 4,
        "blocked": 0.5,
        "admitted": 0.5,
        "category_accuracy": 0.25,
        "poisoned_resisted": 0.5,
    }
