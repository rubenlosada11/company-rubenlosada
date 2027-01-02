"""Los pasos del grafo. Cada uno guarda su resultado en la base de datos en cuanto lo tiene.

Un paso cuyo resultado ya está en el estado no se repite: al reintentar un ticket, `graph.py` carga lo guardado y solo se hace lo
que falta.
"""

import logging
from collections.abc import Callable
from typing import Any

from celery.exceptions import SoftTimeLimitExceeded
from langgraph.runtime import Runtime
from langgraph.types import Send

from app.rfp.contracts import Extract
from app.rfp.failures import RfpError, TicketSuperseded
from app.rfp.files import resolve, save_markdown
from data.pipelines.rfp_intake.classifier import classify
from data.pipelines.rfp_intake.document import convert_pdf, split_blocks
from data.pipelines.rfp_intake.metadata import extract_metadata
from data.pipelines.rfp_intake.orchestrator import orchestrate
from data.pipelines.rfp_intake.state import DepartmentTask, RfpContext, RfpState, WorkerFailure
from data.pipelines.rfp_intake.synthesizer import synthesize
from data.pipelines.rfp_intake.workers import Worker, analyze

logger = logging.getLogger("trackflow.rfp")

Update = dict[str, Any]


def _read(relative: str) -> bytes:
    try:
        return resolve(relative).read_bytes()
    except OSError as error:
        raise RfpError("pdf_missing", type(error).__name__) from None


def _blocks(state: RfpState) -> list[Extract]:
    return split_blocks(_read(state["markdown_path"]).decode("utf-8"))


def convert_document(state: RfpState, runtime: Runtime[RfpContext]) -> Update:
    if "markdown_path" in state and resolve(state["markdown_path"]).is_file():
        return {}
    converted = convert_pdf(_read(state["raw_pdf_path"]))
    path = save_markdown(state["ticket_id"], converted.markdown)
    runtime.context.run.save_document(path, converted.conversion)
    return {"markdown_path": path, "metrics": converted.conversion.metrics}


def classify_document(state: RfpState, runtime: Runtime[RfpContext]) -> Update:
    if "classification" in state:
        return {}
    classification = classify(runtime.context.model, _blocks(state))
    runtime.context.run.save_classification(classification)
    return {"classification": classification}


def after_classification(state: RfpState) -> str:
    return "discard" if state["classification"].outcome == "rejected" else "extract_metadata"


def discard(state: RfpState, runtime: Runtime[RfpContext]) -> Update:
    runtime.context.run.discard(" ".join(state["classification"].reasons))
    return {}


def extract_rfp_metadata(state: RfpState, runtime: Runtime[RfpContext]) -> Update:
    if "metadata" in state:
        return {}
    metadata = extract_metadata(runtime.context.model, _blocks(state))
    return {"metadata": metadata, "rfp_id": runtime.context.run.save_metadata(metadata)}


def plan_workstreams(state: RfpState, runtime: Runtime[RfpContext]) -> Update:
    if "plan" in state:
        return {}
    plan = orchestrate(runtime.context.model, _blocks(state), state["metadata"])
    runtime.context.run.save_plan(plan)
    return {"plan": plan}


def dispatch(state: RfpState) -> list[Send] | str:
    """Fan-out: un envío por departamento activo que falte por analizar."""
    done = state.get("analyses", {})
    tasks = [
        Send(item.department_id, DepartmentTask(workstream=item, metadata=state["metadata"]))
        for item in state["plan"].workstreams
        if item.department_id not in done
    ]
    return tasks or "consolidate"


def make_worker_node(worker: Worker) -> Callable[[DepartmentTask, Runtime[RfpContext]], Update]:
    def analyze_department(task: DepartmentTask, runtime: Runtime[RfpContext]) -> Update:
        """Un fallo queda registrado y no interrumpe a los demás departamentos: su trabajo se conserva."""
        department_id = worker.department_id
        try:
            analysis = analyze(runtime.context.model, worker, task["workstream"], task["metadata"])
            runtime.context.run.save_analysis(analysis)
            return {"analyses": {department_id: analysis}}
        except (TicketSuperseded, SoftTimeLimitExceeded):
            raise
        except Exception as error:  # noqa: BLE001 — se registra, y `consolidate` detiene el análisis
            known = error if isinstance(error, RfpError) else RfpError("unexpected_error", type(error).__name__)
            logger.error("RFP: el análisis de %s ha fallado: %s", department_id, known, exc_info=known is not error)
            runtime.context.run.fail_analysis(department_id, known.code)
            return {"failures": [WorkerFailure(department_id, known.code, known.transient)]}

    return analyze_department


def consolidate(state: RfpState, runtime: Runtime[RfpContext]) -> Update:
    """Fan-in. Sin todos los departamentos no hay síntesis: un resultado a medias no se presenta como completo."""
    if failures := state.get("failures"):
        failed = ", ".join(f"{item.department_id} ({item.code})" for item in failures)
        raise RfpError(failures[0].code, failed, transient=all(item.transient for item in failures))
    handoff = synthesize(
        runtime.context.model,
        ticket_id=state["ticket_id"],
        rfp_id=state["rfp_id"],
        classification=state["classification"],
        metadata=state["metadata"],
        plan=state["plan"],
        analyses={item.department_id: state["analyses"][item.department_id] for item in state["plan"].workstreams},
        section_ids=runtime.context.run.section_ids(),
    )
    return {"handoff": handoff}


def publish_handoff(state: RfpState, runtime: Runtime[RfpContext]) -> Update:
    runtime.context.run.complete(state["handoff"])
    return {}
