/**
 * Solicitudes de propuesta (Hito 9, `/api/rfps` en services/api). Único punto del backoffice que habla con esos endpoints,
 * y los textos con los que se muestran sus estados.
 *
 * Un análisis que falla no es un estado del ticket: sigue «Analizando», con el problema aparte (`processing`).
 */
import { ApiError, apiErrorMessage, fetchApi, http, readJson } from "@/lib/http";
import type {
  Confidence,
  DepartmentId,
  RfpAccepted,
  RfpTicketDetail,
  RfpTicketList,
  RfpTicketSummary,
  SalesAction,
  StepId,
  TicketStatus,
} from "@/types/rfps";

/** Mismo límite que la API (`MAX_PDF_BYTES` en `services/api/app/rfp/files.py`). */
export const MAX_PDF_BYTES = 10 * 1024 * 1024;
export const PAGE_SIZE = 20;

/** El análisis tarda alrededor de medio minuto: con estas esperas cada paso se ve al poco de terminar. */
export const DETAIL_INTERVAL_MS = 2_500;
export const LIST_INTERVAL_MS = 5_000;

export const rfpsApi = {
  list: (offset: number, signal?: AbortSignal) =>
    http.get<RfpTicketList>(`/api/rfps?limit=${PAGE_SIZE}&offset=${offset}`, signal),
  get: (ticketId: string, signal?: AbortSignal) =>
    http.get<RfpTicketDetail>(`/api/rfps/${encodeURIComponent(ticketId)}`, signal),
  retry: (ticketId: string) => http.post<RfpAccepted>(`/api/rfps/${encodeURIComponent(ticketId)}/retry`, {}),
  async upload(file: File): Promise<RfpAccepted> {
    const form = new FormData();
    form.append("file", file);
    // Sin `Content-Type`: el navegador pone `multipart/form-data` con su `boundary`.
    const response = await fetchApi("/api/rfps", {
      method: "POST",
      headers: { Accept: "application/json" },
      body: form,
    });
    return readJson<RfpAccepted>(response);
  },
};

/** Lo que se puede comprobar antes de enviar. El contenido lo comprueba la API. */
export function pdfProblem(file: Pick<File, "name" | "size">): string | null {
  if (!file.name.toLowerCase().endsWith(".pdf")) return "El documento debe ser un PDF.";
  if (file.size === 0) return "El fichero está vacío.";
  if (file.size > MAX_PDF_BYTES) return "El fichero supera el tamaño máximo de 10 MB.";
  return null;
}

/** Los 503 de estos endpoints los redacta la API en español y dicen qué ha pasado con el documento: se muestran tal cual. */
export function rfpErrorMessage(error: unknown, action: string): string {
  if (error instanceof ApiError && error.status === 503 && error.message.trim()) return error.message;
  return apiErrorMessage(error, action);
}

/** Repetir la consulta no cambia nada: no existe, no es un identificador o la sesión ha caducado. */
export function isFinalError(error: unknown): boolean {
  return error instanceof ApiError && error.status >= 400 && error.status < 500;
}

/** Puede cambiar sin que nadie haga nada. Un análisis que ha fallado o está parado espera a que alguien lo reintente. */
export function isInProgress({ status, processing }: Pick<RfpTicketSummary, "status" | "processing">): boolean {
  return status === "analizando" && processing.state !== "failed" && !processing.stalled;
}

export const STATUS_LABELS: Record<TicketStatus, string> = {
  analizando: "Analizando",
  descartado: "Descartado",
  analisis_completo: "Análisis completo",
};

export const STATUS_TONES = { analizando: "blue", descartado: "neutral", analisis_completo: "emerald" } as const;

/** Qué pasa con la ejecución, si hay algo que contar además del estado. */
export function processingNote({
  status,
  processing,
}: Pick<RfpTicketSummary, "status" | "processing">): { text: string; problem: boolean } | null {
  if (status !== "analizando") return null;
  if (processing.state === "failed") return { text: "El análisis ha fallado", problem: true };
  if (processing.stalled) return { text: "El análisis se ha quedado parado", problem: true };
  if (processing.state === "queued") return { text: "En cola", problem: false };
  if (processing.state === "retrying") return { text: "Reintentando tras un fallo temporal", problem: false };
  return null;
}

export function classificationLabel(ticket: Pick<RfpTicketSummary, "classification">): string {
  if (!ticket.classification) return "Pendiente";
  if (ticket.classification.outcome === "rejected") return "No es una RFP";
  return ticket.classification.needs_review ? "RFP por confirmar" : "RFP";
}

export const STEP_LABELS: Record<StepId, string> = {
  received: "Documento recibido",
  document: "Lectura del PDF",
  classification: "¿Es una solicitud de propuesta?",
  metadata: "Datos del cliente y de la solicitud",
  routing: "Reparto entre departamentos",
  departments: "Análisis de cada departamento",
  synthesis: "Resumen para Ventas",
};

export const DEPARTMENT_LABELS: Record<DepartmentId, string> = {
  warehouse: "Warehouse Operations",
  lastmile: "Last Mile and Carrier Management",
  reverse: "Reverse Logistics",
};

export const SERVICE_LABELS = {
  warehousing: "Almacenamiento",
  last_mile: "Última milla",
  reverse_logistics: "Devoluciones",
} as const;

export const CONFIDENCE_LABELS: Record<Confidence, string> = { high: "alta", medium: "media", low: "baja" };

/** En medio de una frase: «Clasificación: solicitud informal». */
export const DOCUMENT_KIND_LABELS = {
  formal_rfp: "RFP formal",
  informal_request: "solicitud informal",
  supplier_offer: "oferta de un proveedor",
  other: "otro tipo de documento",
} as const;

export const LANGUAGE_LABELS = { es: "Español", en: "Inglés", mixed: "Varios", unknown: "No identificado" } as const;

export interface ActionGroups {
  /** Dudas y avisos que conviene resolver antes de mover a nadie. */
  first: SalesAction[];
  departments: SalesAction[];
  client: SalesAction[];
}

export function groupActions(actions: SalesAction[]): ActionGroups {
  const ofKind = (...kinds: SalesAction["kind"][]) => actions.filter((action) => kinds.includes(action.kind));
  return {
    first: ofKind("confirm_classification", "resolve_contradiction", "review_alert", "assign_need"),
    departments: ofKind("request_department"),
    client: ofKind("ask_client"),
  };
}
