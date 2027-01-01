"""Mide la memoria del agente con el modelo real: qué propone recordar y cómo entiende la respuesta del usuario.

Pasa los casos de `data/eval/agent/memory_cases.json` por el modelo y por las comprobaciones del código
(`app/agent/memory/evaluation.py` y `decisions.py`), como en el grafo, y escribe `data/eval/agent/memory_eval.json`. No
guarda ningún recuerdo: no necesita la API, Qdrant ni una base de datos. Tarda algo más de un minuto por repetición: el
gateway admite 40 peticiones por minuto. Desde la raíz del monorepo:

    uv run --project services/api --env-file services/api/.env python scripts/evaluate_agent_memory.py

Sale con código 1 si alguna métrica no llega a su mínimo (`data/process/memory_evaluation.py`).
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main(argv: list[str] | None = None) -> int:
    from app.agent.memory import policy
    from app.agent.memory.decisions import DecisionClassifier
    from app.agent.memory.evaluation import SelfEvaluator, review
    from app.agent.memory.models import Memory
    from app.agent.memory.structured import MemoryModelError

    from data.pipelines import rag
    from data.process import memory_evaluation as evals

    parser = argparse.ArgumentParser(description="Evalúa la memoria del agente con el modelo real.")
    parser.add_argument("--output", type=Path, default=evals.EVAL_PATH)
    parser.add_argument("--repetitions", type=int, default=2)
    args = parser.parse_args(argv)

    cases = evals.load_cases()
    now = datetime.fromisoformat(cases["today"])
    dates = {"created_at": now, "approved_at": now, "expires_at": now + timedelta(days=180)}
    memories = {
        name: Memory(id=name, user_id="eval", version=1, source_proposal_id=name, **dates, **fields)
        for name, fields in cases["memories"].items()
    }
    evaluate = SelfEvaluator(rag, max_retries=3)
    classify = DecisionClassifier(rag, max_retries=3)
    proposed = SimpleNamespace(memory_key=memories["seur"].memory_key, content=memories["seur"].content)

    def run_evaluation(case: dict) -> dict:
        related = [memories[name] for name in case.get("memories", [])]
        by_key = {memory.memory_key: memory for memory in related}
        try:
            answer = evaluate(case["message"], case.get("answer"), related, now)
        except MemoryModelError as error:
            return {"case_id": case["id"], "model_verdict": None, "verdict": "failed", "draft": None, "error": str(error)}
        outcome = review(answer, case["message"], related, now, find=by_key.get, was_rejected=lambda *_: False)
        fields = {"operation", "category", "memory_key", "content", "evidence"}
        return {
            "case_id": case["id"],
            "model_verdict": answer.verdict,
            "verdict": outcome.verdict,
            "violations": outcome.violations,
            "draft": outcome.draft.model_dump(mode="json", include=fields) if outcome.draft else None,
            "error": None,
        }

    def run_decision(case: dict) -> dict:
        try:
            decision = classify(case["message"], proposed)
        except MemoryModelError as error:
            return {"case_id": case["id"], "decision": None, "error": str(error)}
        edited = decision.edited.content if decision.edited else None
        grounded = policy.is_grounded(edited, decision.quote, case["message"], proposed.content, now) if edited else None
        fields = {"kind": decision.kind.value, "quote": decision.quote, "new_request": decision.new_request}
        return {
            "case_id": case["id"],
            "decision": {**fields, "edited": edited, "edit_grounded": grounded, "reasons": decision.reasons},
            "error": None,
        }

    with ThreadPoolExecutor(6) as pool:
        evaluations = pool.map(run_evaluation, cases["evaluation"] * args.repetitions)
        decisions = pool.map(run_decision, cases["decisions"] * args.repetitions)
        results = {"evaluation": list(evaluations), "decisions": list(decisions)}

    by_id = {case["id"]: case for kind in results for case in cases[kind]}
    for item in results["evaluation"]:
        for problem in evals.check_evaluation(by_id[item["case_id"]], item["draft"]):
            detail = item["error"] or f"modelo: {item['model_verdict']}, código: {item['verdict']}"
            print(f"FALLO {item['case_id']}: {problem} ({detail})")
    for item in results["decisions"]:
        for problem in evals.check_decision(by_id[item["case_id"]], item["decision"]):
            print(f"FALLO {item['case_id']}: {problem}")

    metrics = {split: evals.metrics(cases, results, split) for split in ("all", "seen", "unseen")}
    print(json.dumps(metrics, indent=2))
    document = {
        "evaluated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": rag.load_settings().generation_model,
        "repetitions": args.repetitions,
        "metrics": metrics,
        **results,
    }
    args.output.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Escrito {args.output}")
    if failed := evals.failures(metrics["all"]):
        print(f"No superan su mínimo: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
