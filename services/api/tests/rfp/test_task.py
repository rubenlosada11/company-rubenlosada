"""La tarea `rfp.process_ticket`: reintentos, fallos definitivos, mensajes repetidos y caducados."""

import uuid
from types import SimpleNamespace

import pytest
from celery import signals
from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded

from app.celery_app import VISIBILITY_TIMEOUT, celery_app
from app.rfp import runner, store
from app.rfp.failures import MESSAGES, RfpError, RfpStorageError, TicketSuperseded, error_code
from app.rfp.files import StoredPdf
from app.tasks import dead_letters
from app.tasks.rfp import SOFT_TIME_LIMIT, TIME_LIMIT, process_ticket


def new_ticket() -> tuple[uuid.UUID, str]:
    ticket_id, task_id = uuid.uuid4(), str(uuid.uuid4())
    pdf = StoredPdf(path=f"data/raw/rfps/{ticket_id}.pdf", sha256="0" * 64, size=10)
    store.create_ticket(ticket_id, task_id, "solicitud.pdf", pdf, "ana")
    return ticket_id, task_id


def launch(ticket_id, task_id):
    return process_ticket.apply_async(kwargs={"ticket_id": str(ticket_id)}, task_id=task_id)


@pytest.fixture
def pipeline(monkeypatch):
    """Sustituye el grafo por una lista de resultados: uno por intento."""

    def install(*outcomes):
        pending = list(outcomes)

        def run_rfp_intake(run):
            outcome = pending.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        monkeypatch.setattr(runner, "load_pipeline", lambda: SimpleNamespace(run_rfp_intake=run_rfp_intake))
        return pending

    return install


def test_a_transient_failure_is_retried_on_the_same_ticket(pipeline):
    pipeline(RfpError("model_unavailable", transient=True), RfpStorageError("OperationalError", transient=True), "completed")
    ticket_id, task_id = new_ticket()
    result = launch(ticket_id, task_id)
    assert result.get() == {"ticket_id": str(ticket_id), "outcome": "completed"}
    assert store.get_ticket(ticket_id).ticket.attempts == 3 and dead_letters.get(task_id) is None


@pytest.mark.parametrize(
    ("error", "attempts", "code", "reason"),
    [
        (RfpError("model_unavailable", transient=True), 4, "model_unavailable", "retries_exhausted"),
        (RfpError("pdf_encrypted"), 1, "pdf_encrypted", "permanent_error"),
        (KeyError("bug"), 1, "unexpected_error", "permanent_error"),
        (SoftTimeLimitExceeded(), 1, "time_limit", "time_limit"),
    ],
)
def test_a_final_failure_is_written_on_the_ticket_and_in_the_dlq(pipeline, error, attempts, code, reason):
    pipeline(*[error] * 4)
    ticket_id, task_id = new_ticket()
    launch(ticket_id, task_id)
    ticket = store.get_ticket(ticket_id).ticket
    assert (ticket.status, ticket.processing_state, ticket.attempts) == ("analizando", "failed", attempts)
    assert (ticket.error_code, ticket.error_message) == (code, MESSAGES[code])
    row = dead_letters.get(task_id)
    assert row["reason"] == reason and row["task_kwargs"] == {"ticket_id": str(ticket_id)}


def test_while_it_waits_for_a_retry_the_ticket_says_so(pipeline):
    ticket_id, task_id = new_ticket()
    store.TicketRun.claim(ticket_id, task_id)
    process_ticket.on_retry(ConnectionError(), task_id, (), {"ticket_id": str(ticket_id)}, None)
    assert store.get_ticket(ticket_id).ticket.processing_state == "retrying"
    assert store.TicketRun.claim(ticket_id, task_id) is not None


@pytest.mark.parametrize("message", ["de otra tarea", "ya terminado"])
def test_a_repeated_or_old_message_does_nothing(pipeline, message):
    ticket_id, task_id = new_ticket()
    if message == "ya terminado":
        store.mark_failed(ticket_id, task_id, "expired")
    pending = pipeline("completed")
    before = store.get_ticket(ticket_id).ticket
    result = launch(ticket_id, task_id if message == "ya terminado" else str(uuid.uuid4()))
    assert result.get()["outcome"] == "skipped" and pending == ["completed"]
    assert store.get_ticket(ticket_id).ticket == before


def test_losing_the_ticket_halfway_is_not_a_failure(pipeline):
    pipeline(TicketSuperseded("x"))
    ticket_id, task_id = new_ticket()
    assert launch(ticket_id, task_id).get()["outcome"] == "skipped"
    assert dead_letters.get(task_id) is None and store.get_ticket(ticket_id).ticket.error_code is None


def test_a_message_that_expires_in_the_queue_fails_its_ticket():
    ticket_id, task_id = new_ticket()
    request = SimpleNamespace(id=task_id, kwargs={"ticket_id": str(ticket_id)}, retries=0, hostname="w")
    signals.task_revoked.send(sender=process_ticket, request=request, expired=True, terminated=False, signum=None)
    ticket = store.get_ticket(ticket_id).ticket
    assert (ticket.processing_state, ticket.error_code) == ("failed", "expired") and store.can_retry(ticket)


def test_a_hard_time_limit_arrives_from_the_parent_process():
    ticket_id, task_id = new_ticket()
    process_ticket.on_failure(TimeLimitExceeded(TIME_LIMIT), task_id, (), {"ticket_id": str(ticket_id)}, None)
    assert store.get_ticket(ticket_id).ticket.error_code == "time_limit"


def test_if_the_ticket_cannot_be_marked_the_worker_keeps_going(monkeypatch, caplog):
    def broken(*args):
        raise RfpStorageError("OperationalError")

    monkeypatch.setattr(store, "mark_failed", broken)
    ticket_id, task_id = new_ticket()
    process_ticket.on_failure(RfpError("model_unavailable"), task_id, (), {"ticket_id": str(ticket_id)}, None)
    assert "rfp_ticket_not_marked" in caplog.text


def test_error_code_looks_at_the_whole_chain():
    try:
        try:
            raise RfpError("pdf_missing")
        except RfpError as error:
            raise RuntimeError("envoltorio") from error
    except RuntimeError as wrapped:
        assert error_code(wrapped) == "pdf_missing"
    assert error_code(ValueError()) == error_code(None) == "unexpected_error"


def test_the_worker_knows_the_task_and_its_limits():
    assert "app.tasks.rfp" in celery_app.conf.include and process_ticket.name in celery_app.tasks
    assert (process_ticket.soft_time_limit, process_ticket.time_limit) == (SOFT_TIME_LIMIT, TIME_LIMIT)
    # Redis no puede reentregar una tarea que aún está en marcha.
    assert TIME_LIMIT < VISIBILITY_TIMEOUT.total_seconds()
