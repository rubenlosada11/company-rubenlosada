"""Contratos del análisis de una RFP. Los comparten el grafo, la base de datos, la API y la Parte 2 del hito.

Todo dato que sale del documento lleva su `Evidence`: la cita literal y el bloque del que procede. Lo que el documento no
dice es `None` y tiene su pregunta en `MissingInformation`; nunca un valor supuesto.
"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

CONTRACT_NAME = "trackflow.rfp_intake.handoff"
# Cambia la primera cifra si se quita o se reinterpreta un campo; la segunda, si solo se añaden campos opcionales.
CONTRACT_VERSION = "1.0"

DepartmentId = Literal["warehouse", "lastmile", "reverse"]
Service = Literal["warehousing", "last_mile", "reverse_logistics"]
Country = Literal["US", "ES", "other"]
Currency = Literal["USD", "EUR"]


class Contract(BaseModel):
    # Una clave desconocida es un error: un contrato duradero no puede perder datos en silencio.
    model_config = ConfigDict(extra="forbid")


class Evidence(Contract):
    quote: str
    block_id: str
    section: str | None = None


class DatedText(Contract):
    """Una fecha como la escribe el cliente. `value` solo si el documento da día, mes y año."""

    text: str
    value: date | None = None
    evidence: Evidence


class SourcedText(Contract):
    text: str
    evidence: Evidence


class Figure(Contract):
    """Un dato concreto del documento. `amount` y `unit`, solo si es una cantidad."""

    concept: str
    label: str
    value: str
    amount: float | None = None
    unit: str | None = None
    evidence: Evidence


class MissingInformation(Contract):
    """Lo que falta y la pregunta que Ventas tiene que hacer al cliente."""

    field: str
    label: str
    question: str
    department_id: DepartmentId | None = None


class Statement(Contract):
    source: str
    value: str
    evidence: Evidence


class Contradiction(Contract):
    """Afirmaciones incompatibles. Se conservan todas: nadie elige ni promedia."""

    concept: str
    description: str
    statements: list[Statement]


class Alert(Contract):
    """Aviso para Ventas. `rule` identifica la norma de TrackFlow o la comprobación que lo ha generado."""

    rule: str
    message: str
    evidence: Evidence | None = None


# --- Documento ---------------------------------------------------------------------------------------------------------


class Readability(Contract):
    """Métricas de `py-readability-metrics`, calibradas para inglés. Si no son aplicables, `None` y el motivo."""

    applicable: bool
    reason: str | None = None
    flesch_reading_ease: float | None = None
    flesch_kincaid_grade: float | None = None
    gunning_fog: float | None = None


class DocumentMetrics(Contract):
    characters: int
    words: int
    sections: int
    pages: int
    tables: int
    # Aproximación (un token por cada cuatro caracteres): sirve para estimar el coste, no para facturar.
    estimated_tokens: int
    pdf_bytes: int
    markdown_bytes: int
    conversion_ms: int
    language: Literal["es", "en", "mixed", "unknown"]
    readability: Readability


class DocumentConversion(Contract):
    converter: str
    converted_at: datetime
    warnings: list[str]
    metrics: DocumentMetrics


# --- Clasificación -----------------------------------------------------------------------------------------------------


class Classification(Contract):
    """Decisión del clasificador después de las comprobaciones del código.

    `needs_review`: el documento sigue adelante, pero la clasificación es dudosa y Ventas debe confirmarla. Solo se descarta
    (`rejected`) con una decisión firme y una cita que la apoye.
    """

    outcome: Literal["accepted", "rejected"]
    needs_review: bool
    document_kind: Literal["formal_rfp", "informal_request", "supplier_offer", "other"]
    confidence: Literal["high", "medium", "low"]
    reasons: list[str]
    evidence: list[Evidence]
    ambiguous_elements: list[str]


# --- Metadatos y reparto -----------------------------------------------------------------------------------------------


class MonthlyVolume(Contract):
    amount: int
    unit: str
    evidence: Evidence

    @property
    def text(self) -> str:
        """«12.000 pedidos al mes», como lo escriben los agentes."""
        return f"{self.amount:,} {self.unit}".replace(",", ".")


class RequestedService(Contract):
    service: Service
    evidence: Evidence


class RfpMetadata(Contract):
    client_name: SourcedText | None
    client_country: Country | None
    # El país como aparece en el documento, también cuando no es un mercado de TrackFlow.
    client_country_evidence: SourcedText | None
    # Sale del país (CONTEXT §5): Estados Unidos, USD; España, EUR. Sin país conocido no hay moneda.
    currency: Currency | None
    services_requested: list[RequestedService]
    services_excluded: list[RequestedService]
    monthly_volume: MonthlyVolume | None
    # Fecha límite para presentar la propuesta. El inicio del servicio que pide el cliente es otro dato.
    deadline: DatedText | None
    service_start: DatedText | None
    budget_range: SourcedText | None
    missing_information: list[MissingInformation]


class Requirement(Contract):
    text: str
    evidence: Evidence


class Extract(Contract):
    block_id: str
    section: str | None
    text: str


class Workstream(Contract):
    """El encargo de un departamento: qué analizar y con qué partes del documento."""

    department_id: DepartmentId
    department: str
    owner: str
    objective: str
    requirements: list[Requirement]
    data_needed: list[str]
    missing_information: list[str]
    extracts: list[Extract]


class InactiveDepartment(Contract):
    department_id: DepartmentId
    department: str
    reason: str
    evidence: Evidence | None = None


class UnassignedNeed(Contract):
    """Algo que pide el cliente y que ningún departamento de la propuesta cubre. No se le inventa un responsable."""

    mention: str
    reason: str
    evidence: Evidence


class RoutingPlan(Contract):
    workstreams: list[Workstream]
    inactive_departments: list[InactiveDepartment]
    unassigned_needs: list[UnassignedNeed]
    alerts: list[Alert]


# --- Análisis por departamento -----------------------------------------------------------------------------------------


class KeyAspect(Contract):
    text: str
    evidence: Evidence


class DepartmentAnalysis(Contract):
    department_id: DepartmentId
    key_aspects: list[KeyAspect]
    figures: list[Figure]
    missing_information: list[MissingInformation]
    contradictions: list[Contradiction]
    alerts: list[Alert]


# --- Resultado y handoff -----------------------------------------------------------------------------------------------


class DepartmentBrief(Contract):
    """Qué tiene que pedir Ventas a un departamento y a quién."""

    department_id: DepartmentId
    department: str
    owner: str
    request: str
    workstream: Workstream
    analysis: DepartmentAnalysis
    section_id: str


class SalesAction(Contract):
    kind: Literal[
        "confirm_classification",
        "request_department",
        "ask_client",
        "resolve_contradiction",
        "assign_need",
        "review_alert",
    ]
    # Persona o parte a la que se dirige. `None`: lo decide Ventas.
    addressee: str | None
    text: str
    department_id: DepartmentId | None = None


class HandoffPayload(Contract):
    """Resultado del synthesizer y entrada de la Parte 2, que no necesita volver a convertir ni analizar el PDF."""

    contract: Literal["trackflow.rfp_intake.handoff"] = CONTRACT_NAME
    contract_version: str = CONTRACT_VERSION
    ticket_id: str
    rfp_id: str
    generated_at: datetime
    executive_summary: str
    classification: Classification
    metadata: RfpMetadata
    departments: list[DepartmentBrief]
    inactive_departments: list[InactiveDepartment]
    unassigned_needs: list[UnassignedNeed]
    missing_information: list[MissingInformation]
    contradictions: list[Contradiction]
    alerts: list[Alert]
    sales_actions: list[SalesAction]
