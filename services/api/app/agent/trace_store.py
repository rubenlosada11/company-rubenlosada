"""Almacén de traces del agente: tabla `agent_traces` en la base de `DATABASE_URL`, como el resto de la API.

- **PostgreSQL / Supabase**: la tabla la crea `migrations/20261227120000_agent_traces.sql` y `…230000_agent_traces_status.sql`
  admite los estados de la Parte 2. La API nunca la crea ni la altera: si falta algo, el trace no se guarda y queda un
  error en el log.
- **SQLite** (sin `DATABASE_URL`, desarrollo local y tests): se crea una tabla equivalente al primer uso.

Consulta por consola, desde `services/api`:

    uv run --env-file .env python -m app.agent.trace_store              # últimas ejecuciones
    uv run --env-file .env python -m app.agent.trace_store <trace_id>   # trace completo en JSON
"""

import argparse
import json
import sys
import threading
import uuid
import weakref
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Column, DateTime, Engine, Float, Index, MetaData, Table, Text, Uuid, insert, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import SQLAlchemyError

from app.database import get_engine

TABLE_NAME = "agent_traces"
MIGRATION_FILE = "migrations/20261227120000_agent_traces.sql"
STATUS_MIGRATION_FILE = "migrations/20261227230000_agent_traces_status.sql"

# `MetaData` propio: el `create_all` del inventario no debe crearla en PostgreSQL sin la seguridad de la migración.
metadata = MetaData()

agent_traces = Table(
    TABLE_NAME,
    metadata,
    Column("trace_id", Uuid, primary_key=True),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("status", Text, nullable=False),
    Column("duration_ms", Float, nullable=False),
    Column("trace", JSON().with_variant(JSONB(), "postgresql"), nullable=False),
    Index("agent_traces_started_at_idx", "started_at"),
)


class TraceStorageError(Exception):
    """No se ha podido guardar o leer un trace. El mensaje es solo el tipo de error y su SQLSTATE."""


def _storage_error(error: SQLAlchemyError) -> TraceStorageError:
    cause = getattr(error, "orig", None) or error
    sqlstate = getattr(cause, "sqlstate", None)
    return TraceStorageError(type(cause).__name__ + (f" (SQLSTATE {sqlstate})" if sqlstate else ""))


# El candado evita que dos peticiones simultáneas intenten crear la tabla a la vez.
_sqlite_lock = threading.Lock()
_sqlite_ready: "weakref.WeakSet[Engine]" = weakref.WeakSet()


def _engine() -> Engine:
    engine = get_engine()
    if engine.dialect.name == "sqlite":
        with _sqlite_lock:
            if engine not in _sqlite_ready:
                metadata.create_all(engine)
                _sqlite_ready.add(engine)
    return engine


def save_trace(trace: dict[str, Any]) -> None:
    row = {
        "trace_id": uuid.UUID(trace["trace_id"]),
        "started_at": datetime.fromisoformat(trace["started_at"]),
        "status": trace["status"],
        "duration_ms": trace["duration_ms"],
        "trace": trace,
    }
    try:
        with _engine().begin() as connection:
            connection.execute(insert(agent_traces).values(**row))
    except SQLAlchemyError as error:
        raise _storage_error(error) from None


def get_trace(trace_id: str) -> dict[str, Any] | None:
    try:
        key = uuid.UUID(trace_id)
    except ValueError:
        return None
    try:
        with _engine().connect() as connection:
            return connection.execute(
                select(agent_traces.c.trace).where(agent_traces.c.trace_id == key)
            ).scalar_one_or_none()
    except SQLAlchemyError as error:
        raise _storage_error(error) from None


def latest_traces(limit: int = 20) -> list[dict[str, Any]]:
    """Últimos traces, del más reciente al más antiguo."""
    statement = select(agent_traces.c.trace).order_by(agent_traces.c.started_at.desc()).limit(limit)
    try:
        with _engine().connect() as connection:
            return list(connection.execute(statement).scalars())
    except SQLAlchemyError as error:
        raise _storage_error(error) from None


def traces_since(moment: datetime | None = None) -> list[dict[str, Any]]:
    """Traces desde ese momento, o todos, del más antiguo al más reciente."""
    statement = select(agent_traces.c.trace).order_by(agent_traces.c.started_at)
    if moment is not None:
        statement = statement.where(agent_traces.c.started_at >= moment)
    try:
        with _engine().connect() as connection:
            return list(connection.execute(statement).scalars())
    except SQLAlchemyError as error:
        raise _storage_error(error) from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Consulta los traces del agente (tabla agent_traces).")
    parser.add_argument("trace_id", nargs="?", help="Muestra ese trace completo en JSON.")
    parser.add_argument("--limit", type=int, default=20, help="Cuántas ejecuciones listar (por defecto, 20).")
    args = parser.parse_args(argv)
    try:
        if args.trace_id:
            trace = get_trace(args.trace_id)
            if trace is None:
                print("No existe ningún trace con ese identificador.", file=sys.stderr)
                return 1
            print(json.dumps(trace, ensure_ascii=False, indent=2))
            return 0
        for trace in latest_traces(args.limit):
            path = " > ".join(node["node"] for node in trace["nodes"])
            print(f"{trace['started_at']}  {trace['trace_id']}  {trace['status']:<16} {trace['duration_ms']:>8} ms  {path}")
    except TraceStorageError as error:
        print(f"No se han podido leer los traces: {error}. ¿Está aplicada {MIGRATION_FILE}?", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
