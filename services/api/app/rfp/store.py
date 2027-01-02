"""Persistencia de las RFP. PostgreSQL es la única fuente de verdad: Celery y Redis solo transportan el trabajo.

Dos partes:

- **API**: crear un ticket, leerlo, marcar que no se pudo encolar y reabrir uno que falló.
- **Worker** (`TicketRun`): guardar cada paso del análisis. Cada escritura comprueba que el ticket siga siendo de esta tarea
  (`task_id`) y siga abierto; si no, `TicketSuperseded`. Por eso un mensaje duplicado o antiguo no puede escribir nada.

Cada paso se guarda en cuanto termina. Un reintento lee lo guardado (`TicketRun.progress`) y sigue por donde se quedó.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, update
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

from app.reporting.tables import is_transient
from app.rfp.contracts import (
    Classification,
    DepartmentAnalysis,
    DocumentConversion,
    HandoffPayload,
    RfpMetadata,
    RoutingPlan,
)
from app.rfp.failures import MESSAGES, NOT_RETRYABLE, RfpStorageError, TicketSuperseded
from app.rfp.files import StoredPdf
from app.rfp.tables import (
    ANALYZING,
    COMPLETED,
    DISCARDED,
    FAILED,
    QUEUED,
    RETRYING,
    RUNNING,
    SECTION_COMPLETED,
    SECTION_FAILED,
    SUCCEEDED,
    DepartmentSection,
    RfpHandoff,
    RfpMetadataRow,
    RfpTicket,
    rfp_engine,
)

# Un ticket abierto que no avanza en este tiempo está atascado (worker parado o muerto) y se puede reintentar. El paso más
# largo es una llamada al modelo con sus reintentos: unos 6 minutos en el peor caso.
STALLED_AFTER = timedelta(minutes=20)


@contextmanager
def _transaction() -> Iterator[Session]:
    try:
        with Session(rfp_engine(), expire_on_commit=False) as session, session.begin():
            yield session
    except SQLAlchemyError as error:
        # Solo el tipo: el mensaje del controlador repite los valores de la consulta.
        cause = getattr(error, "orig", None) or error
        sqlstate = getattr(cause, "sqlstate", None)
        detail = type(cause).__name__ + (f" (SQLSTATE {sqlstate})" if sqlstate else "")
        raise RfpStorageError(detail, transient=is_transient(error)) from None


def _now() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    """SQLite devuelve las fechas sin zona; siempre se guardan en UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


# --- API ---------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TicketRecord:
    ticket: RfpTicket
    metadata: RfpMetadataRow | None = None
    sections: list[DepartmentSection] = field(default_factory=list)
    handoff: RfpHandoff | None = None


def is_stalled(ticket: RfpTicket, now: datetime | None = None) -> bool:
    return (
        ticket.processing_state in (QUEUED, RUNNING, RETRYING)
        and (now or _now()) - as_utc(ticket.updated_at) > STALLED_AFTER
    )


def can_retry(ticket: RfpTicket) -> bool:
    if ticket.status != ANALYZING:
        return False
    return is_stalled(ticket) or (ticket.processing_state == FAILED and ticket.error_code not in NOT_RETRYABLE)


def create_ticket(ticket_id: uuid.UUID, task_id: str, filename: str, pdf: StoredPdf, uploaded_by: str) -> RfpTicket:
    now = _now()
    ticket = RfpTicket(
        ticket_id=ticket_id,
        original_filename=filename,
        raw_pdf_path=pdf.path,
        pdf_sha256=pdf.sha256,
        pdf_bytes=pdf.size,
        uploaded_by=uploaded_by,
        task_id=task_id,
        created_at=now,
        updated_at=now,
    )
    with _transaction() as session:
        session.add(ticket)
    return ticket


def list_tickets(limit: int, offset: int) -> tuple[list[TicketRecord], int]:
    """Del más reciente al más antiguo, y el total."""
    with _transaction() as session:
        rows = session.exec(
            select(RfpTicket, RfpMetadataRow)
            .join(RfpMetadataRow, isouter=True)
            .order_by(col(RfpTicket.created_at).desc(), col(RfpTicket.ticket_id))
            .limit(limit)
            .offset(offset)
        ).all()
        total = session.exec(select(func.count()).select_from(RfpTicket)).one()
    return [TicketRecord(ticket, metadata) for ticket, metadata in rows], total


def _sections(session: Session, ticket_id: uuid.UUID) -> list[DepartmentSection]:
    return list(
        session.exec(
            select(DepartmentSection)
            .where(DepartmentSection.ticket_id == ticket_id)
            .order_by(col(DepartmentSection.created_at), col(DepartmentSection.department_id))
        )
    )


def get_ticket(ticket_id: uuid.UUID) -> TicketRecord | None:
    with _transaction() as session:
        ticket = session.get(RfpTicket, ticket_id)
        if ticket is None:
            return None
        return TicketRecord(
            ticket,
            session.get(RfpMetadataRow, ticket.rfp_id) if ticket.rfp_id else None,
            _sections(session, ticket_id),
            session.get(RfpHandoff, ticket_id),
        )


def reopen(ticket: RfpTicket, task_id: str) -> bool:
    """Entrega el ticket a una tarea nueva. `False` si otra petición se ha adelantado: solo una lo consigue."""
    with _transaction() as session:
        result = session.exec(
            update(RfpTicket)
            .where(
                col(RfpTicket.ticket_id) == ticket.ticket_id,
                col(RfpTicket.task_id) == ticket.task_id,
                col(RfpTicket.status) == ANALYZING,
            )
            .values(
                task_id=task_id, processing_state=QUEUED, error_code=None, error_message=None, updated_at=_now()
            )
            .returning(col(RfpTicket.ticket_id))
        )
        return result.first() is not None


def mark_failed(ticket_id: uuid.UUID, task_id: str, code: str) -> bool:
    """Fallo definitivo de esta tarea. El ticket sigue en `analizando`: no se ha descartado ni se ha terminado."""
    return _mark(ticket_id, task_id, FAILED, error_code=code, error_message=MESSAGES[code])


def mark_retrying(ticket_id: uuid.UUID, task_id: str) -> bool:
    return _mark(ticket_id, task_id, RETRYING)


def _mark(ticket_id: uuid.UUID, task_id: str, state: str, **values: str) -> bool:
    with _transaction() as session:
        result = session.exec(
            update(RfpTicket)
            .where(
                col(RfpTicket.ticket_id) == ticket_id,
                col(RfpTicket.task_id) == task_id,
                col(RfpTicket.status) == ANALYZING,
                col(RfpTicket.processing_state) != FAILED,
            )
            .values(processing_state=state, updated_at=_now(), **values)
            .returning(col(RfpTicket.ticket_id))
        )
        return result.first() is not None


# --- Worker ------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Progress:
    """Lo que ya está guardado. `None` o vacío: ese paso está por hacer."""

    raw_pdf_path: str
    markdown_path: str | None = None
    conversion: DocumentConversion | None = None
    classification: Classification | None = None
    rfp_id: str | None = None
    metadata: RfpMetadata | None = None
    plan: RoutingPlan | None = None
    analyses: dict[str, DepartmentAnalysis] = field(default_factory=dict)


class TicketRun:
    """Una ejecución del análisis sobre su ticket. La crea `claim`."""

    def __init__(self, ticket_id: uuid.UUID, task_id: str) -> None:
        self.ticket_id = ticket_id
        self._task_id = task_id

    @classmethod
    def claim(cls, ticket_id: uuid.UUID, task_id: str) -> "TicketRun | None":
        """Empieza (o repite) el trabajo. `None` si no hay nada que hacer: terminado, fallido o de otra tarea."""
        with _transaction() as session:
            result = session.exec(
                update(RfpTicket)
                .where(
                    col(RfpTicket.ticket_id) == ticket_id,
                    col(RfpTicket.task_id) == task_id,
                    col(RfpTicket.processing_state).in_((QUEUED, RUNNING, RETRYING)),
                )
                .values(processing_state=RUNNING, attempts=RfpTicket.attempts + 1, updated_at=_now())
                .returning(col(RfpTicket.ticket_id))
            )
            return cls(ticket_id, task_id) if result.first() is not None else None

    @contextmanager
    def _ticket(self) -> Iterator[tuple[Session, RfpTicket]]:
        """El ticket bloqueado dentro de una transacción y con la fecha de avance al día."""
        with _transaction() as session:
            ticket = session.exec(
                select(RfpTicket)
                .where(
                    RfpTicket.ticket_id == self.ticket_id,
                    RfpTicket.task_id == self._task_id,
                    col(RfpTicket.processing_state).in_((RUNNING, RETRYING)),
                )
                .with_for_update()
            ).one_or_none()
            if ticket is None:
                raise TicketSuperseded(str(self.ticket_id))
            ticket.updated_at = _now()
            session.add(ticket)
            yield session, ticket

    def progress(self) -> Progress:
        with self._ticket() as (session, ticket):
            metadata = session.get(RfpMetadataRow, ticket.rfp_id) if ticket.rfp_id else None
            done = [item for item in _sections(session, self.ticket_id) if item.status == SECTION_COMPLETED]
            return Progress(
                raw_pdf_path=ticket.raw_pdf_path,
                markdown_path=ticket.markdown_path,
                conversion=DocumentConversion.model_validate(ticket.conversion) if ticket.conversion else None,
                classification=Classification.model_validate(ticket.classification) if ticket.classification else None,
                rfp_id=str(ticket.rfp_id) if ticket.rfp_id else None,
                metadata=RfpMetadata.model_validate(metadata.details) if metadata else None,
                plan=RoutingPlan.model_validate(ticket.routing_plan) if ticket.routing_plan else None,
                analyses={item.department_id: section_analysis(item) for item in done},
            )

    def save_document(self, markdown_path: str, conversion: DocumentConversion) -> None:
        with self._ticket() as (_, ticket):
            ticket.markdown_path = markdown_path
            ticket.conversion = conversion.model_dump(mode="json")

    def save_classification(self, classification: Classification) -> None:
        with self._ticket() as (_, ticket):
            ticket.classification = classification.model_dump(mode="json")

    def discard(self, reason: str) -> None:
        """Rechazo de negocio: el clasificador ha decidido que no es una RFP."""
        with self._ticket() as (_, ticket):
            ticket.status = DISCARDED
            ticket.discard_reason = reason
            self._finish(ticket)

    def save_metadata(self, metadata: RfpMetadata) -> str:
        with self._ticket() as (session, ticket):
            if ticket.rfp_id is None:
                rfp_id = uuid.uuid4()
                volume = metadata.monthly_volume
                session.add(
                    RfpMetadataRow(
                        rfp_id=rfp_id,
                        client_name=metadata.client_name.text if metadata.client_name else None,
                        client_country=metadata.client_country,
                        currency=metadata.currency,
                        services_requested=[item.service for item in metadata.services_requested],
                        monthly_volume=volume.amount if volume else None,
                        monthly_volume_unit=volume.unit if volume else None,
                        deadline=metadata.deadline.value if metadata.deadline else None,
                        budget_range=metadata.budget_range.text if metadata.budget_range else None,
                        details=metadata.model_dump(mode="json"),
                        created_at=_now(),
                    )
                )
                # La fila tiene que existir antes de que el ticket la referencie.
                session.flush()
                ticket.rfp_id = rfp_id
            return str(ticket.rfp_id)

    def save_plan(self, plan: RoutingPlan) -> None:
        """Guarda el reparto y abre una sección por departamento activo."""
        with self._ticket() as (session, ticket):
            ticket.routing_plan = plan.model_dump(mode="json")
            metadata = session.get(RfpMetadataRow, ticket.rfp_id)
            metadata.departments_needed = [item.department_id for item in plan.workstreams]
            session.add(metadata)
            existing = {item.department_id for item in _sections(session, self.ticket_id)}
            now = _now()
            for item in plan.workstreams:
                if item.department_id not in existing:
                    session.add(
                        DepartmentSection(
                            section_id=uuid.uuid4(),
                            ticket_id=self.ticket_id,
                            department_id=item.department_id,
                            owner=item.owner,
                            created_at=now,
                            updated_at=now,
                        )
                    )

    def save_analysis(self, analysis: DepartmentAnalysis) -> None:
        """Sustituye la sección del departamento: repetirlo no añade filas ni aspectos."""
        values = analysis.model_dump(mode="json", exclude={"department_id"})
        self._update_section(analysis.department_id, status=SECTION_COMPLETED, error_code=None, **values)

    def fail_analysis(self, department_id: str, code: str) -> None:
        self._update_section(department_id, status=SECTION_FAILED, error_code=code)

    def _update_section(self, department_id: str, **values: object) -> None:
        with self._ticket() as (session, _):
            section = session.exec(
                select(DepartmentSection).where(
                    DepartmentSection.ticket_id == self.ticket_id, DepartmentSection.department_id == department_id
                )
            ).one()
            for name, value in values.items():
                setattr(section, name, value)
            section.updated_at = _now()
            session.add(section)

    def section_ids(self) -> dict[str, str]:
        with self._ticket() as (session, _):
            return {item.department_id: str(item.section_id) for item in _sections(session, self.ticket_id)}

    def complete(self, payload: HandoffPayload) -> None:
        """Entrega y cierre en una transacción: no hay `analisis_completo` sin handoff ni al revés."""
        with self._ticket() as (session, ticket):
            session.add(
                RfpHandoff(
                    ticket_id=self.ticket_id,
                    contract_version=payload.contract_version,
                    payload=payload.model_dump(mode="json"),
                    created_at=_now(),
                )
            )
            ticket.status = COMPLETED
            self._finish(ticket)

    @staticmethod
    def _finish(ticket: RfpTicket) -> None:
        ticket.processing_state = SUCCEEDED
        ticket.finished_at = ticket.updated_at


def section_analysis(section: DepartmentSection) -> DepartmentAnalysis:
    """Contrato de una sección completada."""
    return DepartmentAnalysis(
        department_id=section.department_id,
        key_aspects=section.key_aspects or [],
        figures=section.figures or [],
        missing_information=section.missing_information or [],
        contradictions=section.contradictions or [],
        alerts=section.alerts or [],
    )
