"""Arranque del servidor MCP con uvicorn en un hilo, y de la API real en otro proceso."""

import json
import os
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from trackflow_mcp.config import Settings
from trackflow_mcp.server import create_app

from tests.support.idp import FakeIdp

REPO_ROOT = Path(__file__).resolve().parents[4]


@contextmanager
def running_mcp(api_url: str, email: str, password: str, transport=None, **options) -> Iterator[tuple[Settings, FakeIdp]]:
    """Servidor MCP en un puerto libre, con su propio emisor de pruebas."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        server_url = f"http://127.0.0.1:{port}/mcp"
        idp = FakeIdp(audience=server_url)
        settings = Settings(
            server_url=server_url,
            issuer=idp.issuer,
            api_url=api_url,
            api_email=email,
            api_password=password,
            port=port,
            **options,
        )
        server = uvicorn.Server(uvicorn.Config(create_app(settings, transport), log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 30
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("El servidor MCP no ha arrancado")
                time.sleep(0.02)
            yield settings, idp
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            idp.close()


@contextmanager
def real_api() -> Iterator[dict[str, str]]:
    """API real con datos temporales (`scripts/temporary_api.py`), en el entorno de `services/api`."""
    # Sin el VIRTUAL_ENV de este proyecto, que `uv` avisaría de ignorar.
    env = {name: value for name, value in os.environ.items() if name != "VIRTUAL_ENV"}
    process = subprocess.Popen(
        ["uv", "run", "--project", "services/api", "python", "scripts/temporary_api.py"],
        cwd=REPO_ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        line = process.stdout.readline()
        if not line:
            raise RuntimeError("La API real no ha arrancado (mira su salida de error)")
        yield json.loads(line)
    finally:
        process.stdin.close()  # la API se cierra sola y borra sus datos
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
