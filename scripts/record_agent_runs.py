"""Graba las corridas de referencia del agente de soporte (LangGraph) para los evals offline.

Ejecuta cada caso de `data/eval/agent/cases.json` con el agente real (Qdrant, embeddings y modelo de generación), lee su
trace **de la base** donde ha quedado guardado, lo evalúa y, solo si todos superan los evals, los escribe en
`data/eval/agent/reference_runs.json`. Después, `tests/pipelines/test_agent_evals.py` los evalúa sin red.

El agente consulta los gestores por el servidor MCP **real** (`mcps/trackflow-mcp`), que este script arranca en otro
proceso delante de la API **real** con datos temporales (`scripts/temporary_api.py`). Lo único simulado es el emisor OAuth.
Así cualquiera obtiene los mismos registros y no se tocan las bases ni los usuarios del desarrollador, aunque el `.env`
apunte a Supabase.

El gateway admite 40 peticiones por minuto: si se lanza a la vez que otra evaluación, las esperas quedan en los traces.

Hay que volver a grabar si cambian el grafo, los modelos, los prompts o la documentación. Desde la raíz del monorepo:

    uv run --project services/api --env-file services/api/.env python scripts/record_agent_runs.py
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.temporary_api import isolated_environment, running_api, seed_data


@contextmanager
def running_mcp_server(api_url: str, account: dict[str, str]) -> Iterator[dict[str, str]]:
    """Servidor MCP real, en su propio entorno Python. Devuelve la conexión del agente."""
    folder = REPO_ROOT / "mcps" / "trackflow-mcp"
    env = {name: value for name, value in os.environ.items() if name != "VIRTUAL_ENV"}
    env |= {
        "TRACKFLOW_API_URL": api_url,
        "TRACKFLOW_API_EMAIL": account["email"],
        "TRACKFLOW_API_PASSWORD": account["password"],
    }
    process = subprocess.Popen(
        ["uv", "run", "--project", str(folder), "python", "-m", "tests.support.stack"],
        cwd=folder,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        line = process.stdout.readline()
        if not line:
            raise RuntimeError("El servidor MCP no ha arrancado (mira su salida de error)")
        yield json.loads(line)
    finally:
        process.stdin.close()  # el servidor se cierra solo
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()


@contextmanager
def faulty_url(fault: str) -> Iterator[str]:
    """Dirección con un fallo de red real: nadie escucha (`connection_error`) o nadie contesta (`timeout`)."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/mcp"
        if fault == "timeout":
            yield url  # acepta la conexión, pero no responde
            return
    yield url


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Graba y evalúa las corridas de referencia del agente.")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    with isolated_environment():
        return record(args.output)


def record(output: Path | None) -> int:
    # Importaciones aquí: después de aislar el entorno y de añadir la raíz a sys.path.
    import httpx2
    from app.agent.mcp_client import McpSettings, McpTools
    from app.agent.service import SupportAgent
    from app.agent.trace_store import get_trace

    from data.pipelines import rag
    from data.process.agent_evaluation import REFERENCE_RUNS_PATH, evaluate_case, load_cases
    from data.process.rag import load_corpus

    documents = {document.source_document: document.text for document in load_corpus().documents}
    account = seed_data()
    failed = False

    def run_case(case: dict[str, Any], url: str, settings: McpSettings) -> dict[str, Any]:
        evidence = None
        if case.get("evidence"):
            headers = {"Authorization": f"Bearer {account['token']}"}
            response = httpx2.get(url + case["evidence"], headers=headers, timeout=10)
            response.raise_for_status()
            # Sin texto libre: el fichero se versiona.
            evidence = {key: value for key, value in response.json().items() if key not in ("title", "description")}
        if case.get("fault"):
            with faulty_url(case["fault"]) as target:
                run = SupportAgent(rag, mcp=McpTools(replace(settings, url=target))).ask(case["question"])
        else:
            run = SupportAgent(rag, mcp=McpTools(settings)).ask(case["question"])
        trace = get_trace(run.trace_id) if run.trace_stored else None
        return {"case_id": case["id"], "evidence": evidence, "trace": trace}

    cases = load_cases()
    with running_api() as url, running_mcp_server(url, account) as connection, ThreadPoolExecutor(4) as pool:
        settings = McpSettings(
            url=connection["TRACKFLOW_MCP_URL"],
            token_url=connection["MCP_OAUTH_TOKEN_URL"],
            client_id=connection["MCP_CLIENT_ID"],
            client_secret=connection["MCP_CLIENT_SECRET"],
        )
        runs = list(pool.map(lambda case: run_case(case, url, settings), cases))
    for case, run in zip(cases, runs, strict=True):
        trace = run["trace"]
        problems = (
            evaluate_case(case, trace, documents, run["evidence"]) if trace else ["el trace no se ha guardado"]
        )
        print(f"{'OK   ' if not problems else 'FALLO'} {case['id']}: {trace['status'] if trace else '-'}")
        print(*(f"      - {problem}" for problem in problems), sep="\n", end="\n" if problems else "")
        failed = failed or bool(problems)

    if failed:
        print(json.dumps(runs, ensure_ascii=False, indent=2))
        print("No se escribe nada: alguna corrida no supera sus evals.", file=sys.stderr)
        return 1
    result = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "langgraph": version("langgraph"),
        "runs": runs,
    }
    output = output or REFERENCE_RUNS_PATH
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Escrito {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
