/** Hito 9 — capa de las solicitudes de propuesta (`lib/rfps.ts`), con `fetch` simulado. */
import type * as RfpsModule from "@/lib/rfps";
import { TOKEN_KEY } from "@/lib/session";
import type { Processing, SalesAction, TicketStatus } from "@/types/rfps";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

let fetchMock: jest.Mock;

async function load() {
  jest.resetModules();
  process.env.NEXT_PUBLIC_API_BASE_URL = "http://api.test";
  const rfps: typeof RfpsModule = await import("@/lib/rfps");
  const http = await import("@/lib/http");
  return { ...rfps, ApiError: http.ApiError };
}

beforeEach(() => {
  const storage = new Map([[TOKEN_KEY, "token-de-prueba"]]);
  Object.defineProperty(globalThis, "window", {
    value: {
      localStorage: { getItem: (key: string) => storage.get(key) ?? null, removeItem: (key: string) => storage.delete(key) },
      dispatchEvent: () => true,
    },
    configurable: true,
    writable: true,
  });
  fetchMock = jest.fn();
  global.fetch = fetchMock;
});

afterAll(() => {
  delete (globalThis as { window?: unknown }).window;
});

const ticket = (status: TicketStatus, state: Processing["state"], stalled = false) => ({
  status,
  processing: { state, stalled, error_code: null, error_message: null, can_retry: false },
});

describe("pdfProblem", () => {
  it("acepta un PDF y rechaza lo que la API no admitiría", async () => {
    const { pdfProblem, MAX_PDF_BYTES } = await load();
    expect(pdfProblem({ name: "Solicitud.PDF", size: 10 })).toBeNull();
    expect(pdfProblem({ name: "grande.pdf", size: MAX_PDF_BYTES })).toBeNull();
    expect(pdfProblem({ name: "grande.pdf", size: MAX_PDF_BYTES + 1 })).toContain("10 MB");
    expect(pdfProblem({ name: "carta.docx", size: 10 })).toContain("PDF");
    expect(pdfProblem({ name: "vacio.pdf", size: 0 })).toContain("vacío");
  });
});

describe("rfpsApi", () => {
  it("sube el fichero como multipart con el token y sin fijar el Content-Type", async () => {
    const { rfpsApi } = await load();
    fetchMock.mockResolvedValue(json(202, { ticket_id: "t1", status: "analizando" }));
    await expect(rfpsApi.upload(new File(["%PDF-"], "a.pdf"))).resolves.toEqual({ ticket_id: "t1", status: "analizando" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://api.test/api/rfps");
    expect(init.method).toBe("POST");
    expect((init.body as FormData).get("file")).toBeInstanceOf(File);
    expect(init.headers.get("Authorization")).toBe("Bearer token-de-prueba");
    expect(init.headers.has("Content-Type")).toBe(false);
  });

  it("pide la página, el detalle y el reintento en sus rutas", async () => {
    const { rfpsApi } = await load();
    fetchMock.mockImplementation(async () => json(200, {}));
    await rfpsApi.list(20);
    await rfpsApi.get("../users");
    await rfpsApi.retry("t1");
    expect(fetchMock.mock.calls.map(([url, init]) => `${init.method} ${url}`)).toEqual([
      "GET http://api.test/api/rfps?limit=20&offset=20",
      "GET http://api.test/api/rfps/..%2Fusers",
      "POST http://api.test/api/rfps/t1/retry",
    ]);
  });

  it("muestra el motivo del 503 que redacta la API y un texto fijo con un 500", async () => {
    const { rfpsApi, rfpErrorMessage } = await load();
    const detail = "El documento se ha guardado, pero la cola de tareas no responde.";
    fetchMock.mockResolvedValueOnce(json(503, { detail }));
    const unavailable = await rfpsApi.retry("t1").catch((error: unknown) => error);
    expect(rfpErrorMessage(unavailable, "reintentar el análisis")).toBe(detail);
    fetchMock.mockResolvedValueOnce(json(500, { detail: "psycopg.OperationalError" }));
    const internal = await rfpsApi.get("t1").catch((error: unknown) => error);
    expect(rfpErrorMessage(internal, "cargar la solicitud")).not.toContain("psycopg");
  });
});

describe("estados", () => {
  it("solo sigue consultando lo que puede cambiar solo", async () => {
    const { isInProgress } = await load();
    expect(isInProgress(ticket("analizando", "queued"))).toBe(true);
    expect(isInProgress(ticket("analizando", "running"))).toBe(true);
    expect(isInProgress(ticket("analizando", "retrying"))).toBe(true);
    expect(isInProgress(ticket("analizando", "failed"))).toBe(false);
    expect(isInProgress(ticket("analizando", "running", true))).toBe(false);
    expect(isInProgress(ticket("descartado", "succeeded"))).toBe(false);
    expect(isInProgress(ticket("analisis_completo", "succeeded"))).toBe(false);
  });

  it("un fallo no cambia el estado del ticket: se cuenta aparte", async () => {
    const { processingNote, STATUS_LABELS } = await load();
    expect(Object.keys(STATUS_LABELS)).toEqual(["analizando", "descartado", "analisis_completo"]);
    expect(processingNote(ticket("analizando", "failed"))).toEqual({ text: "El análisis ha fallado", problem: true });
    expect(processingNote(ticket("analizando", "running", true))?.problem).toBe(true);
    expect(processingNote(ticket("analizando", "queued"))).toEqual({ text: "En cola", problem: false });
    expect(processingNote(ticket("analizando", "running"))).toBeNull();
    expect(processingNote(ticket("analisis_completo", "succeeded"))).toBeNull();
  });

  it("distingue una RFP clara, una dudosa y una que no lo es", async () => {
    const { classificationLabel } = await load();
    const of = (outcome: "accepted" | "rejected", needs_review: boolean) =>
      classificationLabel({ classification: { outcome, needs_review, confidence: "high" } });
    expect([of("accepted", false), of("accepted", true), of("rejected", false)]).toEqual([
      "RFP",
      "RFP por confirmar",
      "No es una RFP",
    ]);
    expect(classificationLabel({ classification: null })).toBe("Pendiente");
  });

  it("no insiste con un 404 y sí con un fallo de red o del servidor", async () => {
    const { isFinalError, ApiError } = await load();
    expect(isFinalError(new ApiError("no existe", 404))).toBe(true);
    expect(isFinalError(new ApiError("sin conexión", 0))).toBe(false);
    expect(isFinalError(new ApiError("no disponible", 503))).toBe(false);
    expect(isFinalError(new TypeError("x"))).toBe(false);
  });
});

describe("groupActions", () => {
  it("no pierde ninguna acción y pone primero lo que hay que aclarar", async () => {
    const { groupActions } = await load();
    const kinds: SalesAction["kind"][] = [
      "confirm_classification",
      "resolve_contradiction",
      "review_alert",
      "request_department",
      "ask_client",
      "assign_need",
    ];
    const actions = kinds.map((kind) => ({ kind, text: kind, addressee: null, department_id: null }));
    const groups = groupActions(actions);
    expect(groups.first.map((action) => action.kind)).toEqual([
      "confirm_classification",
      "resolve_contradiction",
      "review_alert",
      "assign_need",
    ]);
    expect([...groups.first, ...groups.departments, ...groups.client]).toHaveLength(actions.length);
  });
});
