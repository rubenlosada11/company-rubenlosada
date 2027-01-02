/** Respuestas de `/api/rfps` (`services/api/app/rfp/schemas.py` y `contracts.py`). */

export type TicketStatus = "analizando" | "descartado" | "analisis_completo";
export type ProcessingState = "queued" | "running" | "retrying" | "succeeded" | "failed";
export type DepartmentId = "warehouse" | "lastmile" | "reverse";
export type Confidence = "high" | "medium" | "low";
export type StepId =
  | "received"
  | "document"
  | "classification"
  | "metadata"
  | "routing"
  | "departments"
  | "synthesis";
export type StepState = "done" | "current" | "pending" | "failed" | "skipped";

export interface RfpAccepted {
  ticket_id: string;
  status: TicketStatus;
}

export interface Processing {
  state: ProcessingState;
  error_code: string | null;
  error_message: string | null;
  /** Lleva demasiado tiempo sin avanzar. */
  stalled: boolean;
  can_retry: boolean;
}

export interface ClassificationSummary {
  outcome: "accepted" | "rejected";
  confidence: Confidence;
  needs_review: boolean;
}

export interface RfpTicketSummary {
  ticket_id: string;
  rfp_id: string | null;
  filename: string;
  client_name: string | null;
  status: TicketStatus;
  processing: Processing;
  classification: ClassificationSummary | null;
  departments_needed: DepartmentId[] | null;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
}

export interface RfpTicketList {
  items: RfpTicketSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface Evidence {
  quote: string;
  block_id: string;
  section: string | null;
}

export interface Sourced {
  text: string;
  evidence: Evidence;
}

export interface Classification extends ClassificationSummary {
  document_kind: "formal_rfp" | "informal_request" | "supplier_offer" | "other";
  reasons: string[];
  evidence: Evidence[];
  ambiguous_elements: string[];
}

export interface DocumentInfo {
  warnings: string[];
  metrics: {
    words: number;
    sections: number;
    pages: number;
    tables: number;
    estimated_tokens: number;
    language: "es" | "en" | "mixed" | "unknown";
    readability: {
      applicable: boolean;
      reason: string | null;
      flesch_reading_ease: number | null;
      flesch_kincaid_grade: number | null;
      gunning_fog: number | null;
    };
  };
}

export interface RequestedService {
  service: "warehousing" | "last_mile" | "reverse_logistics";
  evidence: Evidence;
}

export interface RfpMetadata {
  client_name: Sourced | null;
  client_country: "US" | "ES" | "other" | null;
  client_country_evidence: Sourced | null;
  currency: "USD" | "EUR" | null;
  services_requested: RequestedService[];
  services_excluded: RequestedService[];
  monthly_volume: { amount: number; unit: string; evidence: Evidence } | null;
  deadline: Sourced | null;
  service_start: Sourced | null;
  budget_range: Sourced | null;
}

export interface MissingInformation {
  field: string;
  label: string;
  question: string;
  department_id: DepartmentId | null;
}

export interface Contradiction {
  concept: string;
  description: string;
  statements: { source: string; value: string; evidence: Evidence }[];
}

export interface Alert {
  rule: string;
  message: string;
  evidence: Evidence | null;
}

export interface DepartmentBrief {
  department_id: DepartmentId;
  department: string;
  owner: string;
  request: string;
  workstream: { objective: string; requirements: Sourced[] };
  analysis: {
    key_aspects: Sourced[];
    figures: { concept: string; label: string; value: string; evidence: Evidence }[];
    missing_information: MissingInformation[];
  };
}

export interface SalesAction {
  kind:
    | "confirm_classification"
    | "request_department"
    | "ask_client"
    | "resolve_contradiction"
    | "assign_need"
    | "review_alert";
  addressee: string | null;
  text: string;
  department_id: DepartmentId | null;
}

export interface RfpResult {
  executive_summary: string;
  metadata: RfpMetadata;
  departments: DepartmentBrief[];
  inactive_departments: { department_id: DepartmentId; department: string; reason: string; evidence: Evidence | null }[];
  unassigned_needs: { mention: string; reason: string; evidence: Evidence }[];
  contradictions: Contradiction[];
  alerts: Alert[];
  sales_actions: SalesAction[];
}

export interface RfpTicketDetail extends RfpTicketSummary {
  size_bytes: number;
  steps: { id: StepId; state: StepState }[];
  departments: {
    department_id: DepartmentId;
    owner: string;
    status: "pending" | "completed" | "failed";
    error_message: string | null;
  }[];
  document: DocumentInfo | null;
  classification: Classification | null;
  discard_reason: string | null;
  result: RfpResult | null;
}
