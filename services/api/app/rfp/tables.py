"""Tablas de las RFP (SQLModel) y motor para usarlas.

- **PostgreSQL / Supabase**: las crea `migrations/20270102120000_rfp_intake.sql`, con restricciones, índices y RLS. La API nunca
  las crea ni las altera: si faltan, `/api/rfps` responde 503.
- **SQLite** (sin `DATABASE_URL`, desarrollo local y tests): se crean al primer uso.

Los modelos tienen su propio registro para que el `create_all` del inventario (`app/database.py`) no las cree en PostgreSQL sin
la seguridad de la migración.
"""

import threading
import uuid
import weakref
from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Column, DateTime, Engine, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import registry
from sqlmodel import Field, SQLModel

from app.database import get_engine

MIGRATION_FILE = "migrations/20270102120000_rfp_intake.sql"

# Estados de negocio del ticket en la Parte 1 (CONTEXT-agentic-workflows.es.md §2.3).
ANALYZING = "analizando"
DISCARDED = "descartado"
COMPLETED = "analisis_completo"

# Estado técnico de la ejecución. No es un estado del ticket: un fallo no es un descarte ni un análisis terminado.
QUEUED = "queued"
RUNNING = "running"
RETRYING = "retrying"
SUCCEEDED = "succeeded"
FAILED = "failed"

SECTION_PENDING = "pending"
SECTION_COMPLETED = "completed"
SECTION_FAILED = "failed"


def _json() -> JSON:
    """`jsonb` en PostgreSQL. `None` se guarda como NULL y no como el valor JSON `null`."""
    return JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")


def _moment(nullable: bool = False) -> Column:
    return Column(DateTime(timezone=True), nullable=nullable)


class RfpModel(SQLModel, registry=registry()):
    """Base de las tablas de RFP, con metadatos separados de los del inventario."""


class RfpMetadataRow(RfpModel, table=True):
    """Metadatos de una RFP aceptada. Las columnas son las del CONTEXT; `details` guarda el contrato con sus citas."""

    __tablename__ = "rfp_metadata"
    __table_args__ = (
        CheckConstraint("client_country in ('US', 'ES', 'other')", name="rfp_metadata_client_country_check"),
        CheckConstraint("currency in ('USD', 'EUR')", name="rfp_metadata_currency_check"),
        CheckConstraint("monthly_volume > 0", name="rfp_metadata_monthly_volume_check"),
    )

    rfp_id: uuid.UUID = Field(primary_key=True)
    client_name: str | None = Field(default=None, sa_type=Text)
    client_country: str | None = Field(default=None, sa_type=Text)
    currency: str | None = Field(default=None, sa_type=Text)
    services_requested: list[str] = Field(sa_column=Column(_json(), nullable=False))
    monthly_volume: int | None = None
    monthly_volume_unit: str | None = Field(default=None, sa_type=Text)
    deadline: date | None = None
    budget_range: str | None = Field(default=None, sa_type=Text)
    departments_needed: list[str] | None = Field(default=None, sa_column=Column(_json()))
    details: dict[str, Any] = Field(sa_column=Column(_json(), nullable=False))
    created_at: datetime = Field(sa_column=_moment())


class RfpTicket(RfpModel, table=True):
    """Un PDF recibido. Las Partes 2 y 3 siguen sobre el mismo ticket."""

    __tablename__ = "rfp_tickets"
    __table_args__ = (
        UniqueConstraint("rfp_id", name="rfp_tickets_rfp_id_key"),
        UniqueConstraint("raw_pdf_path", name="rfp_tickets_raw_pdf_path_key"),
        CheckConstraint(
            "status in ('analizando', 'descartado', 'analisis_completo')", name="rfp_tickets_status_check"
        ),
        CheckConstraint(
            "processing_state in ('queued', 'running', 'retrying', 'succeeded', 'failed')",
            name="rfp_tickets_processing_state_check",
        ),
        # Terminado en negocio ⇔ terminado en lo técnico: un pipeline que ha fallado no puede dar un ticket por hecho.
        CheckConstraint(
            "(status = 'analizando') = (processing_state <> 'succeeded')", name="rfp_tickets_finished_check"
        ),
        CheckConstraint("(status = 'analizando') = (finished_at is null)", name="rfp_tickets_finished_at_check"),
        CheckConstraint(
            "(status = 'descartado') = (discard_reason is not null)", name="rfp_tickets_discard_reason_check"
        ),
        CheckConstraint("status <> 'analisis_completo' or rfp_id is not null", name="rfp_tickets_completed_check"),
        CheckConstraint("(processing_state = 'failed') = (error_code is not null)", name="rfp_tickets_error_check"),
        Index("rfp_tickets_created_at_idx", "created_at"),
    )

    ticket_id: uuid.UUID = Field(primary_key=True)
    rfp_id: uuid.UUID | None = Field(default=None, foreign_key="rfp_metadata.rfp_id")
    status: str = Field(default=ANALYZING, sa_type=Text)
    original_filename: str = Field(sa_type=Text)
    raw_pdf_path: str = Field(sa_type=Text)
    pdf_sha256: str = Field(sa_type=Text)
    pdf_bytes: int
    uploaded_by: str = Field(sa_type=Text)
    # Única tarea autorizada a escribir en este ticket: un mensaje antiguo o duplicado no coincide y no hace nada.
    task_id: str = Field(sa_type=Text)
    processing_state: str = Field(default=QUEUED, sa_type=Text)
    attempts: int = 0
    error_code: str | None = Field(default=None, sa_type=Text)
    error_message: str | None = Field(default=None, sa_type=Text)
    markdown_path: str | None = Field(default=None, sa_type=Text)
    conversion: dict[str, Any] | None = Field(default=None, sa_column=Column(_json()))
    classification: dict[str, Any] | None = Field(default=None, sa_column=Column(_json()))
    discard_reason: str | None = Field(default=None, sa_type=Text)
    routing_plan: dict[str, Any] | None = Field(default=None, sa_column=Column(_json()))
    created_at: datetime = Field(sa_column=_moment())
    updated_at: datetime = Field(sa_column=_moment())
    finished_at: datetime | None = Field(default=None, sa_column=_moment(nullable=True))


class DepartmentSection(RfpModel, table=True):
    """Análisis de un departamento. Las Partes 2 y 3 añadirán aquí el borrador, la evaluación y la aprobación."""

    __tablename__ = "rfp_department_sections"
    __table_args__ = (
        UniqueConstraint("ticket_id", "department_id", name="rfp_department_sections_ticket_department_key"),
        CheckConstraint(
            "department_id in ('warehouse', 'lastmile', 'reverse')", name="rfp_department_sections_department_check"
        ),
        CheckConstraint(
            "status in ('pending', 'completed', 'failed')", name="rfp_department_sections_status_check"
        ),
        CheckConstraint(
            "(status = 'completed') = (key_aspects is not null)", name="rfp_department_sections_key_aspects_check"
        ),
    )

    section_id: uuid.UUID = Field(primary_key=True)
    ticket_id: uuid.UUID = Field(foreign_key="rfp_tickets.ticket_id")
    department_id: str = Field(sa_type=Text)
    owner: str = Field(sa_type=Text)
    status: str = Field(default=SECTION_PENDING, sa_type=Text)
    key_aspects: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(_json()))
    figures: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(_json()))
    missing_information: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(_json()))
    contradictions: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(_json()))
    alerts: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(_json()))
    error_code: str | None = Field(default=None, sa_type=Text)
    created_at: datetime = Field(sa_column=_moment())
    updated_at: datetime = Field(sa_column=_moment())


class RfpHandoff(RfpModel, table=True):
    """Entrega a la Parte 2. Existe si y solo si el ticket está en `analisis_completo`: se escriben juntos."""

    __tablename__ = "rfp_handoffs"

    ticket_id: uuid.UUID = Field(primary_key=True, foreign_key="rfp_tickets.ticket_id")
    contract_version: str = Field(sa_type=Text)
    payload: dict[str, Any] = Field(sa_column=Column(_json(), nullable=False))
    created_at: datetime = Field(sa_column=_moment())


_sqlite_lock = threading.Lock()
_sqlite_ready: "weakref.WeakSet[Engine]" = weakref.WeakSet()


def rfp_engine() -> Engine:
    """Motor de `DATABASE_URL`. En SQLite crea las tablas la primera vez; en PostgreSQL las crea la migración."""
    engine = get_engine()
    if engine.dialect.name == "sqlite":
        with _sqlite_lock:
            if engine not in _sqlite_ready:
                RfpModel.metadata.create_all(engine)
                _sqlite_ready.add(engine)
    return engine
