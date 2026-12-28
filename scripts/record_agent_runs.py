"""Graba las corridas de referencia del agente de soporte (LangGraph) para los evals offline.

Ejecuta cada caso de `data/eval/agent/cases.json` con el agente real (Qdrant, embeddings y modelo de generación), lee su
trace **de la base** donde ha quedado guardado, lo evalúa y, solo si todos superan los evals, los escribe en
`data/eval/agent/reference_runs.json`. Después, `tests/pipelines/test_agent_evals.py` los evalúa sin red.

Las tools consultan por HTTP una instancia **real** de la API que arranca este script en un puerto libre, con bases
temporales y los datos semilla oficiales (`scripts/seed_incidents.py` y `app/seed_inventory.py`). Así cualquiera obtiene
los mismos registros y no se tocan las bases ni los usuarios del desarrollador, aunque el `.env` apunte a Supabase.

El gateway admite 40 peticiones por minuto: si se lanza a la vez que otra evaluación, las esperas quedan en los traces.

Hay que volver a grabar si cambian el grafo, los modelos, los prompts o la documentación. Desde la raíz del monorepo:

    uv run --project services/api --env-file services/api/.env python scripts/record_agent_runs.py
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def isolate(folder: Path) -> None:
    """Bases y clave temporales. Antes de importar `app`: algunas se leen al importar."""
    os.environ.update(
        AUTH_DB_PATH=str(folder / "auth.json"),
        INCIDENTS_DB_PATH=str(folder / "incidents.json"),
        SUPPLIERS_DB_PATH=str(folder / "suppliers.json"),
        DATABASE_URL=f"sqlite:///{(folder / 'inventory.db').as_posix()}",
        SECRET_KEY=secrets.token_urlsafe(48),
        RESEND_API_KEY="",
    )


def seed_data() -> str:
    """Datos semilla oficiales y un usuario. Devuelve su token."""
    from app.auth_models import Role, UserCreate
    from app.database import get_engine, incidents_table
    from app.security import create_access_token
    from app.seed_inventory import seed_inventory
    from app.services.users import create_user
    from sqlmodel import Session

    from scripts import seed_incidents

    user, _ = create_user(UserCreate(email="evals@trackflow.test", password=secrets.token_urlsafe(16)), role=Role.USER)
    with incidents_table() as table:
        seed_incidents.seed(table, seed_incidents.leer_csv(seed_incidents.CSV_POR_DEFECTO))
    with Session(get_engine()) as session:
        seed_inventory(session, user.id)
    return create_access_token(user.id)[0]


@contextmanager
def running_api() -> Iterator[str]:
    """La API completa con uvicorn, en un hilo y un puerto libre."""
    import uvicorn
    from app.main import app

    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 60
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("La API no ha arrancado")
            time.sleep(0.05)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


@contextmanager
def faulty_url(fault: str) -> Iterator[str]:
    """Dirección con un fallo de red real: nadie escucha (`connection_error`) o nadie contesta (`timeout`)."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        if fault == "timeout":
            yield url  # acepta la conexión, pero no responde
            return
    yield url


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Graba y evalúa las corridas de referencia del agente.")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    # `ignore_cleanup_errors`: en Windows, SQLite puede tardar en soltar el fichero.
    with tempfile.TemporaryDirectory(prefix="trackflow-evals-", ignore_cleanup_errors=True) as folder:
        isolate(Path(folder))
        try:
            return record(args.output)
        finally:
            from app.database import dispose_engine

            dispose_engine()


def record(output: Path | None) -> int:
    # Importaciones aquí: después de aislar el entorno y de añadir la raíz a sys.path.
    import httpx2
    from app.agent.operational_api import TIMEOUT_SECONDS, OperationalApi
    from app.agent.service import SupportAgent
    from app.agent.trace_store import get_trace

    from data.pipelines import rag
    from data.process.agent_evaluation import REFERENCE_RUNS_PATH, evaluate_case, load_cases
    from data.process.rag import load_corpus

    documents = {document.source_document: document.text for document in load_corpus().documents}
    token = seed_data()
    failed = False

    def run_case(case: dict[str, Any], url: str) -> dict[str, Any]:
        evidence = None
        if case.get("evidence"):
            response = httpx2.get(url + case["evidence"], headers={"Authorization": f"Bearer {token}"}, timeout=10)
            response.raise_for_status()
            # Sin texto libre: el fichero se versiona.
            evidence = {key: value for key, value in response.json().items() if key not in ("title", "description")}
        with faulty_url(case["fault"]) if case.get("fault") else nullcontext(url) as target:
            client = httpx2.Client(base_url=target, timeout=TIMEOUT_SECONDS, trust_env=False)
            run = SupportAgent(rag, api=OperationalApi(client)).ask(case["question"], token)
        trace = get_trace(run.trace_id) if run.trace_stored else None
        return {"case_id": case["id"], "evidence": evidence, "trace": trace}

    cases = load_cases()
    with running_api() as url, ThreadPoolExecutor(4) as pool:
        runs = list(pool.map(lambda case: run_case(case, url), cases))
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
