"""Mide el enrutamiento del agente con el modelo real: qué fuentes elige y con qué argumentos.

Envía cada pregunta de `data/eval/agent/routing_cases.json` al router (`app/agent/routing.py`), varias veces porque el
modelo no es determinista, y escribe `data/eval/agent/routing_eval.json`. Solo decide: no consulta ninguna fuente, así
que no necesita la API ni Qdrant. Tarda algo más de un minuto: el gateway admite 40 peticiones por minuto y hay que
esperar. Desde la raíz del monorepo:

    uv run --project services/api --env-file services/api/.env python scripts/evaluate_agent_routing.py

Sale con código 1 si alguna métrica queda por debajo de `THRESHOLDS` (data/process/agent_evaluation.py).
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main(argv: list[str] | None = None) -> int:
    from app.agent.routing import RoutingError, SourceRouter

    from data.pipelines import rag
    from data.process import agent_evaluation as evals

    parser = argparse.ArgumentParser(description="Evalúa el enrutamiento del agente con el modelo real.")
    parser.add_argument("--output", type=Path, default=evals.ROUTING_EVAL_PATH)
    parser.add_argument("--repetitions", type=int, default=2)
    args = parser.parse_args(argv)

    router = SourceRouter(rag, max_retries=3)

    def decide(case: dict) -> dict:
        try:
            plan = router(case["question"])
        except RoutingError as error:
            return {"case_id": case["id"], "plan": None, "error": str(error)}
        return {"case_id": case["id"], "plan": plan, "error": None}

    cases = evals.load_cases(evals.ROUTING_CASES_PATH)
    with ThreadPoolExecutor(6) as pool:
        decisions = list(pool.map(decide, cases * args.repetitions))
    by_id = {case["id"]: case for case in cases}
    for decision in decisions:
        for problem in evals.check_decision(by_id[decision["case_id"]], decision["plan"]):
            print(f"FALLO {decision['case_id']}: {problem}")

    metrics = {
        split: evals.routing_metrics([case for case in cases if split in ("all", case["split"])], decisions)
        for split in ("all", "seen", "unseen")
    }
    print(json.dumps(metrics, indent=2))
    result = {
        "evaluated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": rag.load_settings().generation_model,
        "repetitions": args.repetitions,
        "metrics": metrics,
        "decisions": decisions,
    }
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Escrito {args.output}")
    below = [name for name, minimum in evals.THRESHOLDS.items() if metrics["all"][name] < minimum]
    if below:
        print(f"Por debajo del umbral: {', '.join(below)}", file=sys.stderr)
    return 1 if below else 0


if __name__ == "__main__":
    raise SystemExit(main())
