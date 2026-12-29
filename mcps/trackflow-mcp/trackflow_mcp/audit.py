"""Registro de cada invocación: una línea JSON en el logger `trackflow.mcp.audit`.

Lleva la fecha, la tool, el cliente OAuth, el resultado, el código de error y la duración. Nunca los argumentos (la
descripción de una incidencia puede contener datos de un cliente), ni el token, ni ninguna cabecera.
"""

import json
import logging
from datetime import UTC, datetime
from typing import Literal

logger = logging.getLogger("trackflow.mcp.audit")


def record(
    tool: str | None,
    client_id: str | None,
    outcome: Literal["ok", "error", "denied"],
    duration_ms: float,
    error_code: str | None = None,
    http_status: int | None = None,
) -> None:
    entry = {
        "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "tool": tool,
        "client_id": client_id,
        "outcome": outcome,
        "error_code": error_code,
        "http_status": http_status,
        "duration_ms": round(duration_ms, 1),
    }
    logger.info(json.dumps({key: value for key, value in entry.items() if value is not None}, ensure_ascii=False))
