"""El grafo de RFP completo, con un modelo de prueba y una base SQLite temporal: rutas, paralelismo, fallos y persistencia.

Ejecución, desde la raíz del monorepo:

    uv run --project services/api python -m pytest tests/pipelines/test_rfp_graph.py
"""

import ast
import threading
from pathlib import Path

import pytest

pytest.importorskip("langgraph", reason="necesita el entorno de services/api")

from app.database import dispose_engine
from app.rfp import files, store
from app.rfp.contracts import CONTRACT_VERSION, HandoffPayload
from app.rfp.failures import RfpError, TicketSuperseded
from rfp_double import (
    LUNA,
    MODAVIVA,
    RAPIDSHIP,
    ScriptedModel,
    inactive,
    luna_answers,
    modaviva_answers,
    open_ticket,
    quoted,
    rapidship_answers,
    requests,
)

from data.pipelines.rfp_intake import graph, nodes
from data.pipelines.rfp_intake.graph import run_rfp_intake

PACKAGE = Path(graph.__file__).parent


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    """Base de datos y ficheros temporales: ni `data/` ni una base real."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'rfp.db').as_posix()}")
    monkeypatch.setattr(files, "STORAGE_ROOT", tmp_path)
    yield tmp_path
    dispose_engine()


def run(pdf, model):
    ticket_id, task_id = open_ticket(pdf)
    outcome = run_rfp_intake(store.TicketRun.claim(ticket_id, task_id), model)
    return outcome, store.get_ticket(ticket_id)


def reopened(ticket_id):
    """Otro intento sobre el mismo ticket, como hace `POST /api/rfps/{ticket_id}/retry`."""
    assert store.reopen(store.get_ticket(ticket_id).ticket, "otra-tarea")
    return store.TicketRun.claim(ticket_id, "otra-tarea")


# --- Las tres muestras -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pdf", "answers", "departments", "currency"),
    [
        (MODAVIVA, modaviva_answers(), ["warehouse", "reverse"], "EUR"),
        (LUNA, luna_answers(), ["warehouse", "lastmile"], "USD"),
    ],
    ids=["ModaViva", "Luna Cosmetics"],
)
def test_an_accepted_rfp_ends_complete_with_its_handoff(storage, pdf, answers, departments, currency):
    model = ScriptedModel(answers)
    outcome, record = run(pdf, model)
    assert outcome == "completed"
    assert (record.ticket.status, record.ticket.processing_state) == ("analisis_completo", "succeeded")
    assert record.metadata.currency == currency and record.metadata.departments_needed == departments
    assert {item.department_id: item.status for item in record.sections} == dict.fromkeys(departments, "completed")

    handoff = HandoffPayload.model_validate(record.handoff.payload)
    assert (handoff.contract_version, handoff.ticket_id) == (CONTRACT_VERSION, str(record.ticket.ticket_id))
    assert handoff.rfp_id == str(record.ticket.rfp_id)
    assert {item.section_id for item in handoff.departments} == {str(item.section_id) for item in record.sections}
    # Solo se ha preguntado por los departamentos activos.
    assert set(model.purposes()) == {"classifier", "metadata", "orchestrator", "synthesizer", *departments}

    assert (storage / record.ticket.raw_pdf_path).read_bytes() == pdf.read_bytes()
    assert record.ticket.markdown_path == f"data/process/rfps/{record.ticket.ticket_id}/document.md"
    assert (storage / record.ticket.markdown_path).is_file()


def test_a_supplier_offer_is_discarded_with_its_reason_and_nothing_else_runs():
    model = ScriptedModel(rapidship_answers())
    outcome, record = run(RAPIDSHIP, model)
    assert outcome == "discarded" and model.purposes() == ["classifier"]
    assert (record.ticket.status, record.ticket.processing_state) == ("descartado", "succeeded")
    assert "RapidShip" in record.ticket.discard_reason and record.ticket.classification["evidence"]
    assert (record.metadata, record.sections, record.handoff) == (None, [], None)


def test_an_rfp_outside_every_department_is_completed_without_workers():
    answers = luna_answers()
    answers["orchestrator"] = {
        "workstreams": [],
        "inactive_departments": [inactive(name) for name in ("warehouse", "lastmile", "reverse")],
        "unassigned_needs": [quoted("handle warehousing", "B05", mention="Aduanas", reason="No lo hace nadie.")],
    }
    answers["synthesizer"] = {"executive_summary": "Ningún departamento lo cubre.", "department_requests": requests()}
    outcome, record = run(LUNA, ScriptedModel(answers))
    assert outcome == "completed" and record.sections == []
    assert "assign_need" in {item["kind"] for item in record.handoff.payload["sales_actions"]}


# --- Paralelismo -------------------------------------------------------------------------------------------------------


def test_departments_work_at_the_same_time():
    """Cada departamento espera dentro de su llamada a que el otro también haya empezado: en serie, no acabaría."""
    barrier = threading.Barrier(2, timeout=10)
    model = ScriptedModel(modaviva_answers())
    model.on_call = lambda purpose: barrier.wait() if purpose in ("warehouse", "reverse") else None
    outcome, record = run(MODAVIVA, model)
    assert outcome == "completed" and len(record.sections) == 2
    assert graph.MAX_PARALLEL_WORKERS == 3


# --- Fallos ------------------------------------------------------------------------------------------------------------


def test_one_department_failing_keeps_the_others_and_never_completes_the_ticket():
    answers = modaviva_answers()
    answers["reverse"] = RfpError("model_unavailable", "APITimeoutError", transient=True)
    ticket_id, task_id = open_ticket(MODAVIVA)
    model = ScriptedModel(answers)
    with pytest.raises(RfpError) as caught:
        run_rfp_intake(store.TicketRun.claim(ticket_id, task_id), model)
    assert (caught.value.code, caught.value.transient) == ("model_unavailable", True)
    assert "synthesizer" not in model.purposes()
    record = store.get_ticket(ticket_id)
    assert record.ticket.status == "analizando" and record.handoff is None
    assert {item.department_id: (item.status, item.error_code) for item in record.sections} == {
        "warehouse": ("completed", None),
        "reverse": ("failed", "model_unavailable"),
    }

    # El siguiente intento solo hace lo que falta.
    retry = ScriptedModel(modaviva_answers())
    assert run_rfp_intake(reopened(ticket_id), retry) == "completed"
    assert sorted(retry.purposes()) == ["reverse", "synthesizer"]
    assert [item.status for item in store.get_ticket(ticket_id).sections] == ["completed"] * 2


def test_a_bug_in_a_department_is_recorded_and_not_retried_automatically():
    answers = modaviva_answers()
    answers["warehouse"] = KeyError("bug")
    ticket_id, task_id = open_ticket(MODAVIVA)
    with pytest.raises(RfpError) as caught:
        run_rfp_intake(store.TicketRun.claim(ticket_id, task_id), ScriptedModel(answers))
    assert (caught.value.code, caught.value.transient) == ("unexpected_error", False)


@pytest.mark.parametrize("step", ["classifier", "metadata", "orchestrator", "synthesizer"])
def test_a_failure_in_any_step_leaves_the_ticket_open_and_resumes_there(step):
    answers = luna_answers()
    answers[step] = RfpError("model_unavailable", transient=True)
    ticket_id, task_id = open_ticket(LUNA)
    with pytest.raises(RfpError):
        run_rfp_intake(store.TicketRun.claim(ticket_id, task_id), ScriptedModel(answers))
    assert store.get_ticket(ticket_id).ticket.status == "analizando"
    retry = ScriptedModel(luna_answers())
    assert run_rfp_intake(reopened(ticket_id), retry) == "completed"
    assert retry.purposes()[0] == step


def test_a_missing_pdf_is_a_permanent_error(storage):
    ticket_id, task_id = open_ticket(LUNA)
    (storage / store.get_ticket(ticket_id).ticket.raw_pdf_path).unlink()
    with pytest.raises(RfpError) as caught:
        run_rfp_intake(store.TicketRun.claim(ticket_id, task_id), ScriptedModel(luna_answers()))
    assert caught.value.code == "pdf_missing" and not caught.value.transient


def test_a_lost_markdown_is_converted_again(storage):
    answers = luna_answers()
    answers["metadata"] = RfpError("model_unavailable", transient=True)
    ticket_id, task_id = open_ticket(LUNA)
    with pytest.raises(RfpError):
        run_rfp_intake(store.TicketRun.claim(ticket_id, task_id), ScriptedModel(answers))
    (storage / store.get_ticket(ticket_id).ticket.markdown_path).unlink()
    assert run_rfp_intake(reopened(ticket_id), ScriptedModel(luna_answers())) == "completed"


# --- Una sola ejecución escribe ----------------------------------------------------------------------------------------


def test_a_task_that_lost_its_ticket_cannot_write():
    ticket_id, task_id = open_ticket(LUNA)
    old = store.TicketRun.claim(ticket_id, task_id)
    new = reopened(ticket_id)
    with pytest.raises(TicketSuperseded):
        run_rfp_intake(old, ScriptedModel(luna_answers()))
    assert run_rfp_intake(new, ScriptedModel(luna_answers())) == "completed"


def test_losing_the_ticket_in_the_middle_of_a_department_stops_the_run():
    ticket_id, task_id = open_ticket(LUNA)
    model = ScriptedModel(luna_answers())
    model.on_call = lambda purpose: reopened(ticket_id) if purpose == "warehouse" else None
    with pytest.raises(TicketSuperseded):
        run_rfp_intake(store.TicketRun.claim(ticket_id, task_id), model)
    assert store.get_ticket(ticket_id).handoff is None


def test_a_finished_ticket_cannot_be_claimed_or_written_again():
    ticket_id, task_id = open_ticket(LUNA)
    first = store.TicketRun.claim(ticket_id, task_id)
    run_rfp_intake(first, ScriptedModel(luna_answers()))
    assert store.TicketRun.claim(ticket_id, task_id) is None
    handoff = HandoffPayload.model_validate(store.get_ticket(ticket_id).handoff.payload)
    with pytest.raises(TicketSuperseded):
        first.complete(handoff)


# --- Aislamiento -------------------------------------------------------------------------------------------------------


def _imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {item.name for item in node.names}
        elif isinstance(node, ast.ImportFrom):
            found |= {f"{node.module}.{item.name}" for item in node.names}
    return found


def test_the_rfp_graph_is_independent_from_the_support_agent():
    """Del agente de CX solo se usa una regla de seguridad sobre texto suelto: ni su grafo, ni su memoria, ni sus herramientas."""
    used = set().union(*(_imports(path) for path in PACKAGE.rglob("*.py")))
    assert {name for name in used if name.startswith("app.agent")} == {"app.agent.guardrails.rules.embedded_instruction"}
    agent = Path(files.__file__).parents[1] / "agent"
    assert not any("rfp" in name for path in agent.rglob("*.py") for name in _imports(path))
    assert set(nodes.RfpContext.__dataclass_fields__) == {"run", "model"}
