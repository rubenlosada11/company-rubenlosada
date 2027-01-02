"""RFP contra PostgreSQL real (opcional): migración, concurrencia, permisos y análisis completo.

Se salta si no se define `RFP_TEST_DATABASE_URL`, que debe apuntar a un PostgreSQL **local y desechable** con la migración
`20270102120000_rfp_intake.sql` aplicada (y los roles de Supabase `anon`, `authenticated` y `service_role` creados antes). Por
seguridad solo se aceptan `localhost` y `127.0.0.1`: nunca Supabase.

    $env:RFP_TEST_DATABASE_URL = "postgresql+psycopg://postgres:postgres@127.0.0.1:15432/trackflow"
    uv run pytest tests/rfp/test_postgres.py
"""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import make_url, text

from app.database import dispose_engine, get_engine
from app.rfp import store
from app.rfp.files import StoredPdf
from app.rfp.tables import RfpModel
from app.tasks.rfp import process_ticket

URL = os.environ.get("RFP_TEST_DATABASE_URL", "").strip()
TABLES = sorted(RfpModel.metadata.tables)

pytestmark = pytest.mark.skipif(not URL, reason="RFP_TEST_DATABASE_URL sin definir (PostgreSQL local opcional)")


@pytest.fixture(autouse=True)
def postgres(monkeypatch):
    if make_url(URL).host not in ("localhost", "127.0.0.1"):
        pytest.fail("RFP_TEST_DATABASE_URL debe ser un PostgreSQL local y desechable")
    dispose_engine()
    monkeypatch.setenv("DATABASE_URL", URL)


def new_ticket() -> tuple[uuid.UUID, str]:
    ticket_id, task_id = uuid.uuid4(), str(uuid.uuid4())
    pdf = StoredPdf(path=f"data/raw/rfps/{ticket_id}.pdf", sha256="0" * 64, size=10)
    store.create_ticket(ticket_id, task_id, "solicitud.pdf", pdf, "ana")
    return ticket_id, task_id


def test_a_whole_analysis_is_saved_with_its_types(scripted):
    import rfp_double

    scripted(rfp_double.modaviva_answers())
    ticket_id, task_id = rfp_double.open_ticket(rfp_double.MODAVIVA)
    process_ticket.apply_async(kwargs={"ticket_id": str(ticket_id)}, task_id=task_id)
    record = store.get_ticket(ticket_id)
    assert record.ticket.status == "analisis_completo" and record.ticket.updated_at.tzinfo is not None
    with get_engine().connect() as connection:
        row = connection.execute(
            text(
                "select m.currency, m.deadline::text, m.departments_needed ->> 0, h.payload ->> 'contract_version',"
                " jsonb_typeof(t.classification) from public.rfp_tickets t join public.rfp_metadata m using (rfp_id)"
                " join public.rfp_handoffs h using (ticket_id) where t.ticket_id = :id"
            ),
            {"id": ticket_id},
        ).one()
    assert tuple(row) == ("EUR", "2026-08-28", "warehouse", "1.0", "object")


def test_only_one_of_several_simultaneous_retries_gets_the_ticket():
    ticket_id, task_id = new_ticket()
    store.mark_failed(ticket_id, task_id, "expired")
    ticket = store.get_ticket(ticket_id).ticket
    with ThreadPoolExecutor(8) as pool:
        won = list(pool.map(lambda number: store.reopen(ticket, f"tarea-{number}"), range(8)))
    assert won.count(True) == 1


def test_parallel_departments_do_not_overwrite_each_other():
    from app.rfp.contracts import DepartmentAnalysis, Evidence, KeyAspect, RfpMetadata, RoutingPlan, Workstream

    ticket_id, task_id = new_ticket()
    run = store.TicketRun.claim(ticket_id, task_id)
    names = ("warehouse", "lastmile", "reverse")
    run.save_metadata(
        RfpMetadata(
            **dict.fromkeys(RfpMetadata.model_fields) | {"services_requested": [], "services_excluded": [], "missing_information": []}
        )
    )
    shared = {"department": "x", "owner": "x", "objective": "x"}
    empty = {"requirements": [], "data_needed": [], "missing_information": [], "extracts": []}
    run.save_plan(
        RoutingPlan(
            workstreams=[Workstream(department_id=name, **shared, **empty) for name in names],
            inactive_departments=[],
            unassigned_needs=[],
            alerts=[],
        )
    )

    def save(name):
        aspect = KeyAspect(text=name, evidence=Evidence(quote=name, block_id="B01"))
        rest = {"figures": [], "missing_information": [], "contradictions": [], "alerts": []}
        run.save_analysis(DepartmentAnalysis(department_id=name, key_aspects=[aspect], **rest))

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(save, names * 5))
    sections = store.get_ticket(ticket_id).sections
    assert {item.department_id: item.key_aspects[0]["text"] for item in sections} == dict(zip(names, names, strict=True))


def test_rows_are_closed_to_the_public_api_of_supabase():
    query = text(
        "select c.relname, c.relrowsecurity, has_table_privilege(r.rolname, c.oid, 'select, insert, update, delete')"
        " from pg_class c cross join pg_roles r where c.relnamespace = 'public'::regnamespace and c.relname = any(:tables)"
        " and r.rolname in ('anon', 'authenticated', 'service_role')"
    )
    with get_engine().connect() as connection:
        rows = connection.execute(query, {"tables": TABLES}).all()
    assert len(rows) == 12 and all(secured and not allowed for _, secured, allowed in rows)
