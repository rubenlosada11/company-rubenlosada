"""Tarea de negocio: el análisis de una RFP (`data/pipelines/rfp_intake/`), ejecutado por un worker de Celery.

- **Argumentos:** solo `ticket_id`. El PDF está en disco y el estado, en PostgreSQL.
- **Resultado:** está en el ticket (`GET /api/rfps/{ticket_id}`). Lo que guarda Celery solo dice cómo acabó la tarea.
- **Errores:** los reintentos y la DLQ son los de `DeadLetterTask`. Además, el fallo definitivo queda en el ticket: agotar los
  reintentos, superar el tiempo o caducar en la cola. Nunca lo cierra como descartado ni como completo.
- **Idempotencia:** el ticket guarda el `task_id` autorizado. Un mensaje repetido o antiguo termina como `skipped`, y un
  reintento sigue desde el último paso guardado.
"""

import logging
import uuid
from typing import Any

from celery import signals

from app.celery_app import celery_app
from app.rfp import runner, store
from app.rfp.failures import RfpError, TicketSuperseded, error_code
from app.tasks import queue
from app.tasks.base import TIMEOUT, DeadLetterTask, classify
from app.tasks.observability import log_event

PROCESS_TICKET_TASK = "rfp.process_ticket"

# Hasta siete llamadas al modelo, tres de ellas a la vez. Una llamada tarda segundos, pero con sus reintentos puede llegar a
# 6 minutos; el conjunto se corta aquí, muy por debajo de la hora tras la que Redis reentrega el mensaje.
SOFT_TIME_LIMIT = 900
TIME_LIMIT = 960

SKIPPED = "skipped"


def _ticket_id(kwargs: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(kwargs["ticket_id"])
    except (KeyError, TypeError, ValueError):
        return None


class RfpTask(DeadLetterTask):
    """Lleva al ticket lo que Celery decide sobre su tarea."""

    def on_retry(self, exc: BaseException, task_id: str, args: Any, kwargs: Any, einfo: Any) -> None:
        if ticket_id := _ticket_id(kwargs):
            _save(store.mark_retrying, ticket_id, task_id)

    def on_failure(self, exc: BaseException, task_id: str, args: Any, kwargs: Any, einfo: Any) -> None:
        super().on_failure(exc, task_id, args, kwargs, einfo)
        if ticket_id := _ticket_id(kwargs):
            code = "time_limit" if classify(exc) == TIMEOUT else error_code(exc)
            _save(store.mark_failed, ticket_id, task_id, code)


def _save(write: Any, ticket_id: uuid.UUID, task_id: str, *values: str) -> None:
    """Sin base de datos no se puede marcar: el ticket deja de avanzar y a los 20 minutos se puede reintentar."""
    try:
        write(ticket_id, task_id, *values)
    except RfpError as error:
        log_event("rfp_ticket_not_marked", logging.ERROR, ticket_id=str(ticket_id), task_id=task_id, error=str(error))


@signals.task_revoked.connect
def _mark_expired(sender: Any = None, request: Any = None, expired: bool = False, **_: Any) -> None:
    """Un mensaje caducado no llega a ejecutarse ni pasa por `on_failure`."""
    if expired and request is not None and getattr(sender, "name", None) == PROCESS_TICKET_TASK:
        if ticket_id := _ticket_id(getattr(request, "kwargs", None)):
            _save(store.mark_failed, ticket_id, request.id, "expired")


@celery_app.task(
    bind=True, base=RfpTask, name=PROCESS_TICKET_TASK, soft_time_limit=SOFT_TIME_LIMIT, time_limit=TIME_LIMIT
)
def process_ticket(self: RfpTask, ticket_id: str) -> dict[str, str]:
    try:
        run = store.TicketRun.claim(uuid.UUID(ticket_id), self.request.id)
        outcome = runner.load_pipeline().run_rfp_intake(run) if run else SKIPPED
    except TicketSuperseded:
        outcome = SKIPPED
    except Exception as error:
        self.retry_or_fail(error)
    log_event("rfp_processed", ticket_id=ticket_id, task_id=self.request.id, outcome=outcome)
    return {"ticket_id": ticket_id, "outcome": outcome}


def enqueue_ticket(ticket_id: uuid.UUID, task_id: str, owner_id: str) -> None:
    """Encola el análisis con el `task_id` que ya tiene el ticket. `queue.TaskQueueUnavailable` si Redis no responde."""
    queue.submit(process_ticket, kwargs={"ticket_id": str(ticket_id)}, owner_id=owner_id, task_id=task_id)
