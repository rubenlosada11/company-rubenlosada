"""Las tablas de RFP: separadas del inventario, iguales que la migración y con las reglas del ticket en la propia base."""

import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel

from app.rfp import files
from app.rfp.failures import MESSAGES, NOT_RETRYABLE, RfpError
from app.rfp.tables import MIGRATION_FILE, RfpModel, RfpTicket, rfp_engine

MIGRATION = (Path(__file__).resolve().parents[2] / MIGRATION_FILE).read_text(encoding="utf-8")


def _table_sql(name: str) -> str:
    return re.search(rf"create table if not exists public\.{name} \((.*?)\n\);", MIGRATION, re.DOTALL | re.IGNORECASE)[1]


@pytest.mark.parametrize("table", RfpModel.metadata.sorted_tables, ids=lambda table: table.name)
def test_the_migration_has_the_same_columns_and_rules_as_the_models(table):
    sql = _table_sql(table.name)
    for column in table.columns:
        assert re.search(rf"^\s+{column.name} ", sql, re.MULTILINE), f"falta {table.name}.{column.name}"
    for constraint in table.constraints:
        if constraint.name:
            assert constraint.name in sql
    assert f"alter table public.{table.name} enable row level security" in MIGRATION


def test_the_migration_only_adds_rfp_tables():
    statements = re.sub(r"--.*", "", MIGRATION).lower()
    assert not re.search(r"\b(drop|truncate|delete|update)\b", statements)
    assert all(name.startswith("rfp_") for name in re.findall(r"(?:create|alter) table (?:if not exists )?public\.(\w+)", statements))


def test_the_inventory_startup_does_not_create_them():
    assert not set(RfpModel.metadata.tables) & set(SQLModel.metadata.tables)


def _ticket(**values) -> RfpTicket:
    ticket_id, now = uuid.uuid4(), datetime.now(UTC)
    defaults = {
        "ticket_id": ticket_id,
        "original_filename": "a.pdf",
        "raw_pdf_path": f"data/raw/rfps/{ticket_id}.pdf",
        "pdf_sha256": "0",
        "pdf_bytes": 1,
        "uploaded_by": "ana",
        "task_id": "t",
        "created_at": now,
        "updated_at": now,
    }
    return RfpTicket(**{**defaults, **values})


@pytest.mark.parametrize(
    "values",
    [
        {"status": "fallido"},
        {"status": "analisis_completo", "processing_state": "failed", "error_code": "expired"},
        {"status": "analizando", "processing_state": "succeeded"},
        {"status": "descartado", "processing_state": "succeeded", "finished_at": datetime.now(UTC)},
        {"processing_state": "failed"},
    ],
    ids=["estado inventado", "completo con fallo", "abierto y terminado", "descartado sin motivo", "fallo sin código"],
)
def test_the_database_rejects_an_incoherent_ticket(values):
    with pytest.raises(IntegrityError), Session(rfp_engine()) as session, session.begin():
        session.add(_ticket(**values))


# --- Ficheros y mensajes -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["../secreto.pdf", "data/raw/otra.csv", "data/raw/rfps/../../../.env", "data/raw/rfps-otros/a.pdf", "/etc/passwd", "C:/a.ini"],
)
def test_only_the_rfp_folders_can_be_read(path):
    with pytest.raises(RfpError, match="pdf_missing"):
        files.resolve(path)


def test_the_first_uploads_can_arrive_at_the_same_time():
    """Con la carpeta aún sin crear: ninguna subida puede fallar por eso."""
    with ThreadPoolExecutor(16) as pool:
        stored = list(pool.map(lambda _: files.save_pdf(uuid.uuid4(), b"%PDF-"), range(64)))
    assert all(files.resolve(item.path).is_file() for item in stored)


def test_the_original_is_never_overwritten():
    ticket_id = uuid.uuid4()
    stored = files.save_pdf(ticket_id, b"%PDF-uno")
    with pytest.raises(FileExistsError):
        files.save_pdf(ticket_id, b"%PDF-dos")
    assert files.resolve(stored.path).read_bytes() == b"%PDF-uno"


def test_display_names_are_clean_and_short():
    assert files.safe_filename("C:\\docs\\a\nb\x00.pdf") == "ab.pdf"
    long = files.safe_filename("x" * 500 + ".pdf")
    assert len(long) <= files.MAX_FILENAME_LENGTH and long.endswith("….pdf")


def test_every_error_has_a_message_and_unknown_codes_are_a_bug():
    assert NOT_RETRYABLE <= set(MESSAGES)
    with pytest.raises(ValueError, match="desconocido"):
        RfpError("inventado")
