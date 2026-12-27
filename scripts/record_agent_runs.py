"""Graba las corridas de referencia del agente de soporte (LangGraph) para los evals offline.

Ejecuta cada caso de `data/eval/agent/cases.json` con el agente real (Qdrant, embeddings y modelo de generación), lee su
trace **de la base** donde ha quedado guardado, lo evalúa y, solo si todos superan los evals, los escribe en
`data/eval/agent/reference_runs.json`. Después, `tests/pipelines/test_agent_evals.py` los evalúa sin red.

Hay que volver a grabar si cambian el grafo, los modelos, el prompt o la documentación. Desde la raíz del monorepo:

    uv run --project services/api --env-file services/api/.env python scripts/record_agent_runs.py

Los traces se guardan en la base de `DATABASE_URL` (con Supabase, aplica antes la migración de `agent_traces`).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main(argv: list[str] | None = None) -> int:
    # Importaciones aquí: el paquete `data` solo es importable después de añadir la raíz a sys.path.
    from app.agent.service import get_agent
    from app.agent.trace_store import get_trace

    from data.process.agent_evaluation import REFERENCE_RUNS_PATH, evaluate_case, load_cases
    from data.process.rag import load_corpus

    parser = argparse.ArgumentParser(description="Graba y evalúa las corridas de referencia del agente.")
    parser.add_argument("--output", type=Path, default=REFERENCE_RUNS_PATH)
    args = parser.parse_args(argv)

    agent = get_agent()
    documents = {document.source_document: document.text for document in load_corpus().documents}
    runs, failed = [], False
    for case in load_cases():
        run = agent.ask(case["question"])
        trace = get_trace(run.trace_id) if run.trace_stored else None
        problems = evaluate_case(case, trace, documents) if trace else ["el trace no se ha guardado"]
        checkpoints = len(agent.checkpoints(run.trace_id))
        print(f"{'OK   ' if not problems else 'FALLO'} {case['id']}: {run.status}, {checkpoints} checkpoints")
        print(*(f"      - {problem}" for problem in problems), sep="\n", end="\n" if problems else "")
        failed = failed or bool(problems)
        runs.append({"case_id": case["id"], "trace": trace})

    if failed:
        print("No se escribe nada: alguna corrida no supera sus evals.", file=sys.stderr)
        return 1
    result = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "langgraph": version("langgraph"),
        "runs": runs,
    }
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Escrito {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
