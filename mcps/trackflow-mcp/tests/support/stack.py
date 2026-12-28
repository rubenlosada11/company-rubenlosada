"""Servidor MCP con el emisor de pruebas delante de una API ya en marcha. Lo usa `scripts/record_agent_runs.py`, que corre
en otro entorno Python. Escribe una línea JSON con la conexión y se cierra al cerrarse su entrada estándar.

    TRACKFLOW_API_URL=… TRACKFLOW_API_EMAIL=… TRACKFLOW_API_PASSWORD=… uv run python -m tests.support.stack
"""

import json
import os
import secrets
import sys

from tests.support.running import running_mcp

AGENT_SCOPES = {"incidents:read", "inventory:read"}


def main() -> None:
    api = [os.environ[f"TRACKFLOW_API_{name}"] for name in ("URL", "EMAIL", "PASSWORD")]
    with running_mcp(*api) as (settings, idp):
        secret = secrets.token_urlsafe(24)
        idp.clients["trackflow-support-agent"] = (secret, AGENT_SCOPES)
        connection = {
            "TRACKFLOW_MCP_URL": settings.server_url,
            "MCP_OAUTH_TOKEN_URL": idp.token_url,
            "MCP_CLIENT_ID": "trackflow-support-agent",
            "MCP_CLIENT_SECRET": secret,
        }
        print(json.dumps(connection), flush=True)
        sys.stdin.read()


if __name__ == "__main__":
    main()
