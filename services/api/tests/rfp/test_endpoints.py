"""`/api/rfps`: recepción, consulta y reintento, con el análisis completo ejecutado por la tarea de Celery en el mismo proceso.

El modelo responde con un guion (`rfp_double.py`); la base es SQLite temporal y los ficheros van a una carpeta temporal.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.main import app
from app.rfp import files, runner, store
from app.rfp.failures import RfpError, RfpStorageError
from app.rfp.tables import RfpTicket, rfp_engine
from app.tasks import queue, registry
from app.tasks.rfp import process_ticket
from tests.conftest import bearer

PDF = b"%PDF-1.4 contenido"
STEPS = ["received", "document", "classification", "metadata", "routing", "departments", "synthesis"]


@pytest.fixture(scope="module")
def doubles():
    import rfp_double

    return rfp_double


def upload(client, content=PDF, name="solicitud.pdf", content_type="application/pdf"):
    return client.post("/api/rfps", files={"file": (name, content, content_type)})


def stored_pdfs(storage) -> list:
    return list((storage / "data" / "raw" / "rfps").glob("*")) if (storage / "data").exists() else []


@pytest.fixture
def idle(monkeypatch):
    """Encola de verdad (registro incluido) pero sin worker: el ticket se queda en la cola."""
    sent = []
    monkeypatch.setattr(process_ticket, "apply_async", lambda **options: sent.append(options))
    return sent


# --- Recepción ---------------------------------------------------------------------------------------------------------


def test_the_upload_answers_at_once_and_saves_the_ticket_and_the_pdf(client, storage, idle):
    response = upload(client, name="../../RFP ñandú.pdf")
    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"ticket_id", "status"} and body["status"] == "analizando"
    assert response.headers["Location"] == f"/api/rfps/{body['ticket_id']}"

    ticket = store.get_ticket(uuid.UUID(body["ticket_id"])).ticket
    assert ticket.raw_pdf_path == f"data/raw/rfps/{ticket.ticket_id}.pdf"
    assert (storage / ticket.raw_pdf_path).read_bytes() == PDF
    assert ticket.original_filename == "RFP ñandú.pdf"  # solo para mostrarlo: la ruta no lo usa
    # El mensaje lleva el identificador y nada del documento, y su tarea es la que autoriza el ticket.
    assert idle[0]["kwargs"] == {"ticket_id": str(ticket.ticket_id)} and idle[0]["task_id"] == ticket.task_id
    assert registry.lookup(ticket.task_id).task_name == "rfp.process_ticket"


def test_the_same_document_twice_opens_two_tickets(client, storage, idle):
    assert upload(client).json()["ticket_id"] != upload(client).json()["ticket_id"]
    assert len(stored_pdfs(storage)) == 2


@pytest.mark.parametrize(
    ("name", "content", "status", "message"),
    [
        ("factura.docx", PDF, 415, "debe ser un PDF"),
        ("falso.pdf", b"MZ esto es un ejecutable", 415, "no es un PDF"),
        ("vacio.pdf", b"", 422, "vacío"),
        ("grande.pdf", b"%PDF-" + b"0" * files.MAX_PDF_BYTES, 413, "10 MB"),
    ],
    ids=["extensión", "contenido", "vacío", "tamaño"],
)
def test_invalid_files_leave_no_trace(client, storage, idle, name, content, status, message):
    response = upload(client, content, name)
    assert response.status_code == status and message in response.json()["detail"]
    assert stored_pdfs(storage) == [] and store.list_tickets(10, 0) == ([], 0) and idle == []


def test_a_request_without_file_is_a_400(client):
    assert client.post("/api/rfps").status_code == 400


def test_everything_requires_a_user(anon_client):
    ticket = f"/api/rfps/{uuid.uuid4()}"
    responses = [
        upload(anon_client),
        anon_client.get("/api/rfps"),
        anon_client.get(ticket),
        anon_client.post(f"{ticket}/retry"),
    ]
    assert [response.status_code for response in responses] == [401] * 4


def test_if_the_queue_is_down_the_ticket_says_so_and_can_be_retried(client, monkeypatch, idle):
    def down(*args, **kwargs):
        raise registry.TaskRegistryUnavailable("ConnectionError")

    with monkeypatch.context() as patched:
        patched.setattr(registry, "register", down)
        response = upload(client)
        assert response.status_code == 503 and "no ha empezado" in response.json()["detail"]
        detail = client.get(response.headers["Location"]).json()
        assert (detail["status"], detail["processing"]["state"]) == ("analizando", "failed")
        assert detail["processing"]["error_code"] == "queue_unavailable" and detail["processing"]["can_retry"]
        # Si sigue caída, el reintento tampoco finge haber funcionado.
        assert client.post(f"/api/rfps/{detail['ticket_id']}/retry").status_code == 503

    assert client.post(f"/api/rfps/{detail['ticket_id']}/retry").status_code == 202
    assert client.get(response.headers["Location"]).json()["processing"]["state"] == "queued" and len(idle) == 1


def test_if_the_ticket_cannot_be_created_the_pdf_is_removed(client, storage, monkeypatch, idle):
    def broken(*args, **kwargs):
        raise RfpStorageError("UndefinedTable (SQLSTATE 42P01)")

    monkeypatch.setattr(store, "create_ticket", broken)
    response = upload(client)
    assert response.status_code == 503 and "42P01" not in response.text
    assert stored_pdfs(storage) == [] and idle == []


def test_if_the_disk_is_not_writable_there_is_no_ticket(client, monkeypatch, idle):
    def read_only(*args):
        raise OSError(30, "Read-only file system", "/srv/data/raw/rfps")

    monkeypatch.setattr(files, "save_pdf", read_only)
    response = upload(client)
    assert response.status_code == 503 and "/srv" not in response.text
    assert store.list_tickets(10, 0) == ([], 0) and idle == []


# --- Consulta ----------------------------------------------------------------------------------------------------------


def test_a_queued_ticket_shows_only_what_has_happened(client, idle):
    detail = client.get(upload(client).headers["Location"]).json()
    assert [(step["id"], step["state"]) for step in detail["steps"][:3]] == [
        ("received", "done"),
        ("document", "current"),
        ("classification", "pending"),
    ]
    assert detail["processing"] == {
        "state": "queued",
        "error_code": None,
        "error_message": None,
        "stalled": False,
        "can_retry": False,
    }
    assert detail["result"] is None and detail["departments"] == [] and detail["departments_needed"] is None


def test_an_accepted_rfp_from_upload_to_result(client, doubles, scripted):
    scripted(doubles.modaviva_answers())
    detail = client.get(upload(client, doubles.MODAVIVA.read_bytes()).headers["Location"]).json()
    assert (detail["status"], detail["processing"]["state"]) == ("analisis_completo", "succeeded")
    assert [step["state"] for step in detail["steps"]] == ["done"] * 7
    assert detail["client_name"] == "ModaViva, S.L." and detail["departments_needed"] == ["warehouse", "reverse"]
    assert detail["document"]["metrics"]["pages"] == 2 and detail["finished_at"]
    owners = [item["owner"] for item in detail["result"]["departments"]]
    assert owners == ["Ana Whitfield", "Sofía Ramos"]


def test_a_discarded_document_shows_reason_and_evidence(client, doubles, scripted):
    scripted(doubles.rapidship_answers())
    detail = client.get(upload(client, doubles.RAPIDSHIP.read_bytes()).headers["Location"]).json()
    assert detail["status"] == "descartado" and "RapidShip" in detail["discard_reason"]
    assert detail["classification"]["outcome"] == "rejected" and detail["classification"]["evidence"][0]["quote"]
    assert [step["state"] for step in detail["steps"]] == ["done"] * 3 + ["skipped"] * 4
    assert detail["result"] is None and not detail["processing"]["can_retry"]


def test_responses_never_include_paths_hashes_task_or_uploader(client, doubles, scripted):
    scripted(doubles.luna_answers())
    upload(client, doubles.LUNA.read_bytes())
    ticket = store.list_tickets(1, 0)[0][0].ticket
    text = json.dumps([client.get("/api/rfps").json(), client.get(f"/api/rfps/{ticket.ticket_id}").json()])
    for secret in ("data/raw", "data/process", "document.md", ticket.pdf_sha256, ticket.task_id, ticket.uploaded_by):
        assert secret not in text


def test_the_list_goes_from_newest_to_oldest_in_pages(client, idle):
    for number in range(3):
        upload(client, name=f"rfp-{number}.pdf")
    page = client.get("/api/rfps", params={"limit": 2}).json()
    assert ([item["filename"] for item in page["items"]], page["total"]) == (["rfp-2.pdf", "rfp-1.pdf"], 3)
    rest = client.get("/api/rfps", params={"limit": 2, "offset": 2}).json()
    assert [item["filename"] for item in rest["items"]] == ["rfp-0.pdf"]
    assert set(page["items"][0]) == {
        "ticket_id", "rfp_id", "filename", "client_name", "status", "processing", "classification", "departments_needed",
        "created_at", "updated_at", "finished_at",
    }  # fmt: skip
    assert client.get("/api/rfps", params={"limit": 0}).status_code == 422


def test_unknown_and_malformed_identifiers(client):
    assert client.get(f"/api/rfps/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/rfps/no-es-un-uuid").status_code == 422
    assert client.post(f"/api/rfps/{uuid.uuid4()}/retry").status_code == 404


def test_a_broken_database_is_a_503_without_details(client, monkeypatch):
    def broken(*args):
        raise RfpStorageError("OperationalError host=db.interno")

    monkeypatch.setattr(store, "list_tickets", broken)
    monkeypatch.setattr(store, "get_ticket", broken)
    for path in ("/api/rfps", f"/api/rfps/{uuid.uuid4()}"):
        response = client.get(path)
        assert response.status_code == 503 and "interno" not in response.text


# --- Fallos y reintento ------------------------------------------------------------------------------------------------


def test_a_failed_analysis_stays_open_and_the_retry_finishes_it(client, doubles, scripted, make_user):
    answers = doubles.modaviva_answers()
    answers["reverse"] = RfpError("model_unavailable", "HTTP 401")
    scripted(answers)
    location = upload(client, doubles.MODAVIVA.read_bytes()).headers["Location"]
    detail = client.get(location).json()
    assert (detail["status"], detail["processing"]["state"]) == ("analizando", "failed")
    assert detail["processing"]["can_retry"] and "HTTP 401" not in json.dumps(detail)
    assert {item["department_id"]: item["status"] for item in detail["departments"]} == {
        "warehouse": "completed",
        "reverse": "failed",
    }
    assert [step["state"] for step in detail["steps"]] == ["done"] * 5 + ["failed", "pending"]

    # Lo puede reintentar cualquier usuario: las solicitudes son del equipo, no de quien las sube.
    retry = scripted(doubles.modaviva_answers())
    other = TestClient(app, headers=bearer(make_user("otra@trackflow.test")))
    assert other.post(f"{location}/retry").status_code == 202
    assert client.get(location).json()["status"] == "analisis_completo"
    assert sorted(retry.purposes()) == ["reverse", "synthesizer"]


def test_an_unreadable_pdf_cannot_be_retried(client, doubles):
    location = upload(client, doubles.make_pdf(["Hola"])).headers["Location"]
    processing = client.get(location).json()["processing"]
    assert (processing["error_code"], processing["can_retry"]) == ("pdf_without_text", False)
    assert client.post(f"{location}/retry").status_code == 409


def test_a_running_or_finished_ticket_cannot_be_retried(client, doubles, scripted, idle):
    assert client.post(f"{upload(client).headers['Location']}/retry").status_code == 409


def test_a_ticket_that_stopped_moving_can_be_retried(client, idle):
    """El worker murió o nunca estuvo en marcha: el ticket no se queda analizando para siempre."""
    location = upload(client).headers["Location"]
    ticket_id = uuid.UUID(location.rsplit("/", 1)[1])
    with Session(rfp_engine()) as session, session.begin():
        ticket = session.get(RfpTicket, ticket_id)
        ticket.updated_at = datetime.now(UTC) - store.STALLED_AFTER - timedelta(minutes=1)
    processing = client.get(location).json()["processing"]
    assert processing["stalled"] and processing["can_retry"]
    old = store.get_ticket(ticket_id).ticket.task_id
    assert client.post(f"{location}/retry").status_code == 202
    assert store.get_ticket(ticket_id).ticket.task_id != old
    assert client.post(f"{location}/retry").status_code == 409


def test_without_the_pipeline_in_the_deployment_the_ticket_explains_it(client, monkeypatch):
    monkeypatch.setattr(runner, "PIPELINE_MODULE", "data.pipelines.no_existe")
    processing = client.get(upload(client).headers["Location"]).json()["processing"]
    assert processing["error_code"] == "pipeline_unavailable"


def test_the_queue_still_creates_its_own_task_id_for_other_tasks(monkeypatch, idle):
    task_id = queue.submit(process_ticket, kwargs={"ticket_id": "x"}, owner_id="ana")
    assert uuid.UUID(task_id) and idle[0]["task_id"] == task_id
