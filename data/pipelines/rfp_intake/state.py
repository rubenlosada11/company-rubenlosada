"""Estado compartido del grafo: lo justo para coordinar los pasos.

El documento no viaja en el estado, solo la ruta de su Markdown: cada nodo lo lee si lo necesita, y a los departamentos les
llegan únicamente sus extractos (`DepartmentTask`).
"""

import operator
from dataclasses import dataclass
from typing import Annotated, TypedDict

from app.rfp.contracts import (
    Classification,
    DepartmentAnalysis,
    DocumentMetrics,
    HandoffPayload,
    RfpMetadata,
    RoutingPlan,
    Workstream,
)
from app.rfp.store import TicketRun
from data.pipelines.rfp_intake.llm import Model


@dataclass(frozen=True)
class WorkerFailure:
    """Un departamento que no ha terminado. Impide que la síntesis dé el análisis por completo."""

    department_id: str
    code: str
    transient: bool


class RfpState(TypedDict, total=False):
    ticket_id: str
    raw_pdf_path: str
    markdown_path: str
    metrics: DocumentMetrics
    classification: Classification
    rfp_id: str
    metadata: RfpMetadata
    plan: RoutingPlan
    # Los departamentos trabajan a la vez: cada uno añade lo suyo.
    analyses: Annotated[dict[str, DepartmentAnalysis], operator.or_]
    failures: Annotated[list[WorkerFailure], operator.add]
    handoff: HandoffPayload


class DepartmentTask(TypedDict):
    """Lo único que recibe un departamento."""

    workstream: Workstream
    metadata: RfpMetadata


@dataclass(frozen=True)
class RfpContext:
    """Dependencias de la ejecución. No son estado: no cambian ni se guardan."""

    run: TicketRun
    model: Model
