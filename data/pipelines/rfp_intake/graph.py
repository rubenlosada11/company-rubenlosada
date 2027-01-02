"""Grafo de LangGraph del análisis de una RFP y su punto de entrada.

    convert → classify ─┬─ discard → fin (descartado)
                        └─ extract_metadata → orchestrate ─┬─ warehouse ─┐
                                                           ├─ lastmile ──┼─ consolidate → publish → fin (analisis_completo)
                                                           └─ reverse ───┘

Sin checkpointer: la fuente de verdad es PostgreSQL, donde cada nodo guarda su resultado.
"""

import uuid
from dataclasses import fields
from functools import lru_cache
from typing import Literal

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.rfp.store import Progress, TicketRun
from data.pipelines.rfp_intake import nodes
from data.pipelines.rfp_intake.llm import GatewayModel, Model
from data.pipelines.rfp_intake.state import RfpContext, RfpState
from data.pipelines.rfp_intake.workers import WORKERS

# Departamentos a la vez. El gateway admite 40 peticiones por minuto para todo TrackFlow.
MAX_PARALLEL_WORKERS = 3

Outcome = Literal["completed", "discarded"]


def build_graph() -> CompiledStateGraph:
    graph = StateGraph(RfpState, context_schema=RfpContext)
    graph.add_node("convert", nodes.convert_document)
    graph.add_node("classify", nodes.classify_document)
    graph.add_node("discard", nodes.discard)
    graph.add_node("extract_metadata", nodes.extract_rfp_metadata)
    graph.add_node("orchestrate", nodes.plan_workstreams)
    for department_id, worker in WORKERS.items():
        graph.add_node(department_id, nodes.make_worker_node(worker))
        graph.add_edge(department_id, "consolidate")
    graph.add_node("consolidate", nodes.consolidate)
    graph.add_node("publish", nodes.publish_handoff)

    graph.add_edge(START, "convert")
    graph.add_edge("convert", "classify")
    graph.add_conditional_edges("classify", nodes.after_classification, ["discard", "extract_metadata"])
    graph.add_edge("discard", END)
    graph.add_edge("extract_metadata", "orchestrate")
    graph.add_conditional_edges("orchestrate", nodes.dispatch, [*WORKERS, "consolidate"])
    graph.add_edge("consolidate", "publish")
    graph.add_edge("publish", END)
    return graph.compile(name="rfp_intake")


@lru_cache(maxsize=1)
def _graph() -> CompiledStateGraph:
    return build_graph()


def _initial_state(ticket_id: uuid.UUID, progress: Progress) -> RfpState:
    """Lo que ya está guardado de una ejecución anterior. Un campo ausente es un paso por hacer."""
    saved = {item.name: getattr(progress, item.name) for item in fields(progress) if item.name != "conversion"}
    state: RfpState = {"ticket_id": str(ticket_id), **{name: value for name, value in saved.items() if value}}
    if progress.conversion:
        state["metrics"] = progress.conversion.metrics
    return state


def run_rfp_intake(run: TicketRun, model: Model | None = None) -> Outcome:
    """Analiza el ticket de principio a fin, o desde donde se quedó. Los fallos salen como `RfpError`."""
    state = _graph().invoke(
        _initial_state(run.ticket_id, run.progress()),
        {"max_concurrency": MAX_PARALLEL_WORKERS},
        context=RfpContext(run=run, model=model or GatewayModel()),
    )
    return "completed" if "handoff" in state else "discarded"
