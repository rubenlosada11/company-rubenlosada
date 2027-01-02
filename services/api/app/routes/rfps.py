"""Recepción de solicitudes de propuesta (RFP) y consulta de su análisis (`/api/rfps`).

- `POST /api/rfps`: guarda el PDF, abre un ticket, encola el análisis y responde 202 con el `ticket_id`, sin esperar al modelo.
- `GET /api/rfps` y `GET /api/rfps/{ticket_id}`: lo que hay guardado en la base de datos.
- `POST /api/rfps/{ticket_id}/retry`: vuelve a encolar un análisis que falló o se quedó parado.

El análisis lo hace un worker de Celery (`app/tasks/rfp.py`) con el grafo de `data/pipelines/rfp_intake/`.
Diseño: `docs/agentic-workflows/rfp-intake.md`.
"""

import logging
import uuid
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status

from app.dependencies import CurrentUser, get_current_user
from app.rfp import files, schemas, store
from app.rfp.failures import RfpStorageError
from app.rfp.tables import ANALYZING
from app.tasks.queue import TaskQueueUnavailable
from app.tasks.rfp import enqueue_ticket

logger = logging.getLogger("trackflow.rfp")

STORAGE_UNAVAILABLE = "No se ha podido acceder a las solicitudes. Inténtalo de nuevo más tarde."
UPLOAD_UNAVAILABLE = "No se ha podido guardar el documento. Inténtalo de nuevo más tarde."
QUEUE_UNAVAILABLE = (
    "El documento se ha guardado, pero la cola de tareas no responde y el análisis no ha empezado. Reinténtalo desde el "
    "detalle de la solicitud."
)
NOT_FOUND = "No existe ninguna solicitud con ese identificador."
NOT_RETRYABLE = "Esta solicitud no se puede reintentar: está en curso, ya ha terminado o hay que subir otro documento."

router = APIRouter(
    prefix="/api/rfps",
    tags=["rfps"],
    dependencies=[Depends(get_current_user)],
    responses={
        401: {"description": "Sin token o token no válido"},
        503: {"description": "Base de datos, disco o cola de tareas no disponibles"},
    },
)


def _unavailable(message: str, error: Exception) -> NoReturn:
    logger.error("RFP: %s (%s)", message, error if isinstance(error, RfpStorageError) else type(error).__name__)
    raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=message) from None


def _location(response: Response, ticket_id: uuid.UUID) -> None:
    response.headers["Location"] = f"/api/rfps/{ticket_id}"


def _enqueue(ticket_id: uuid.UUID, task_id: str, owner_id: str) -> None:
    """Si no se puede encolar, el ticket lo dice y se puede reintentar: no queda esperando a nadie."""
    try:
        enqueue_ticket(ticket_id, task_id, owner_id)
    except TaskQueueUnavailable as error:
        try:
            store.mark_failed(ticket_id, task_id, "queue_unavailable")
        except RfpStorageError as storage_error:
            _unavailable(STORAGE_UNAVAILABLE, storage_error)
        logger.error("RFP: la cola no responde (%s)", error)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=QUEUE_UNAVAILABLE,
            headers={"Location": f"/api/rfps/{ticket_id}"},
        ) from None


@router.post(
    "",
    response_model=schemas.RfpAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Recibe una RFP en PDF y encola su análisis",
    responses={
        400: {"description": "No se ha enviado ningún fichero"},
        413: {"description": "El fichero supera los 10 MB"},
        415: {"description": "El fichero no es un PDF"},
        422: {"description": "El fichero está vacío"},
    },
)
def create_rfp(
    current_user: CurrentUser,
    response: Response,
    file: Annotated[UploadFile | None, File(description="Documento PDF, hasta 10 MB")] = None,
) -> schemas.RfpAccepted:
    try:
        filename = files.check_filename(file.filename if file else None)
        content = file.file.read(files.MAX_PDF_BYTES + 1)
        files.check_content(content)
    except files.InvalidUpload as error:
        raise HTTPException(error.status, detail=str(error)) from None

    ticket_id, task_id = uuid.uuid4(), str(uuid.uuid4())
    try:
        stored = files.save_pdf(ticket_id, content)
    except OSError as error:
        _unavailable(UPLOAD_UNAVAILABLE, error)
    try:
        store.create_ticket(ticket_id, task_id, filename, stored, current_user.id)
    except RfpStorageError as error:
        files.delete_pdf(stored)
        _unavailable(UPLOAD_UNAVAILABLE, error)
    _enqueue(ticket_id, task_id, current_user.id)
    _location(response, ticket_id)
    return schemas.RfpAccepted(ticket_id=ticket_id, status=ANALYZING)


@router.get("", response_model=schemas.RfpTicketList, summary="Solicitudes recibidas, de la más reciente a la más antigua")
def list_rfps(
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> schemas.RfpTicketList:
    try:
        records, total = store.list_tickets(limit, offset)
    except RfpStorageError as error:
        _unavailable(STORAGE_UNAVAILABLE, error)
    return schemas.RfpTicketList(
        items=[schemas.ticket_summary(record) for record in records], total=total, limit=limit, offset=offset
    )


def _get(ticket_id: uuid.UUID) -> store.TicketRecord:
    try:
        record = store.get_ticket(ticket_id)
    except RfpStorageError as error:
        _unavailable(STORAGE_UNAVAILABLE, error)
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    return record


@router.get(
    "/{ticket_id}",
    response_model=schemas.RfpTicketDetail,
    summary="Estado y resultado del análisis de una solicitud",
    description=(
        "`status` es el estado de negocio (`analizando`, `descartado`, `analisis_completo`) y `processing`, el de la ejecución. "
        "Un análisis que falla sigue en `analizando` con `processing.state = failed`. `result` solo existe en "
        "`analisis_completo`."
    ),
    responses={404: {"description": "No existe"}},
)
def get_rfp(ticket_id: uuid.UUID) -> schemas.RfpTicketDetail:
    return schemas.ticket_detail(_get(ticket_id))


@router.post(
    "/{ticket_id}/retry",
    response_model=schemas.RfpAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Reintenta un análisis que falló o se quedó parado",
    description="Sigue desde el último paso guardado, sin repetir lo que ya está hecho.",
    responses={404: {"description": "No existe"}, 409: {"description": "No se puede reintentar"}},
)
def retry_rfp(ticket_id: uuid.UUID, current_user: CurrentUser, response: Response) -> schemas.RfpAccepted:
    ticket = _get(ticket_id).ticket
    task_id = str(uuid.uuid4())
    try:
        reopened = store.can_retry(ticket) and store.reopen(ticket, task_id)
    except RfpStorageError as error:
        _unavailable(STORAGE_UNAVAILABLE, error)
    if not reopened:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=NOT_RETRYABLE)
    _enqueue(ticket_id, task_id, current_user.id)
    _location(response, ticket_id)
    return schemas.RfpAccepted(ticket_id=ticket_id, status=ANALYZING)
