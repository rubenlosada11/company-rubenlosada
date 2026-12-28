"""La API real de TrackFlow con bases temporales y los datos semilla oficiales, para evals, tests y demostraciones.

No toca las bases ni los usuarios del desarrollador, aunque su `.env` apunte a Supabase. Como módulo lo usa
`record_agent_runs.py`. Como script, arranca la API, escribe una línea JSON con su dirección y la cuenta creada, y se
cierra (borrando los datos) cuando se cierra su entrada estándar o con Ctrl+C. Desde la raíz del monorepo:

    uv run --project services/api python scripts/temporary_api.py [--port 8000]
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
from contextlib import contextmanager
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

EMAIL = "servicio-mcp@trackflow.test"


@contextmanager
def isolated_environment() -> Iterator[None]:
    """Bases y clave temporales. Hay que entrar antes de importar `app`: algunas se leen al importar."""
    # `ignore_cleanup_errors`: en Windows, SQLite puede tardar en soltar el fichero.
    with tempfile.TemporaryDirectory(prefix="trackflow-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        os.environ.update(
            AUTH_DB_PATH=str(folder / "auth.json"),
            INCIDENTS_DB_PATH=str(folder / "incidents.json"),
            SUPPLIERS_DB_PATH=str(folder / "suppliers.json"),
            DATABASE_URL=f"sqlite:///{(folder / 'inventory.db').as_posix()}",
            SECRET_KEY=secrets.token_urlsafe(48),
            RESEND_API_KEY="",
            REGISTRATION_CODE="",
        )
        try:
            yield
        finally:
            from app.database import dispose_engine

            dispose_engine()


def seed_data() -> dict[str, str]:
    """Datos semilla oficiales y una cuenta con rol `user`. Devuelve sus credenciales y un token."""
    from app.auth_models import Role, UserCreate
    from app.database import get_engine, incidents_table
    from app.security import create_access_token
    from app.seed_inventory import seed_inventory
    from app.services.users import create_user
    from sqlmodel import Session

    from scripts import seed_incidents

    password = secrets.token_urlsafe(16)
    user, _ = create_user(UserCreate(email=EMAIL, password=password), role=Role.USER)
    with incidents_table() as table:
        seed_incidents.seed(table, seed_incidents.leer_csv(seed_incidents.CSV_POR_DEFECTO))
    with Session(get_engine()) as session:
        seed_inventory(session, user.id)
    return {"email": EMAIL, "password": password, "token": create_access_token(user.id)[0]}


@contextmanager
def running_api(port: int = 0) -> Iterator[str]:
    """La API completa con uvicorn, en un hilo. `port=0`: uno libre."""
    import uvicorn
    from app.main import app

    listener = socket.create_server(("127.0.0.1", port))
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


def main() -> None:
    parser = argparse.ArgumentParser(description="API de TrackFlow con datos temporales.")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    with isolated_environment():
        account = seed_data()
        with running_api(args.port) as url:
            print(json.dumps({"url": url, **account}), flush=True)
            try:
                sys.stdin.read()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
