/**
 * Hito 7 — capa de integración de la base de conocimiento (`lib/knowledge.ts`) sobre el cliente común (`lib/http.ts`).
 *
 * `fetch` se sustituye por un doble que devuelve respuestas como las de `POST /knowledge/query` (services/api);
 * `window` se simula solo en lo que usa `lib/http.ts` (el token en `localStorage` y el aviso de 401).
 */
import type * as KnowledgeModule from "@/lib/knowledge";
import { TOKEN_KEY, UNAUTHORIZED_EVENT } from "@/lib/session";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

let fetchMock: jest.Mock;
let events: string[];
let storage: Map<string, string>;

function withWindow() {
  storage = new Map([[TOKEN_KEY, "token-de-prueba"]]);
  events = [];
  const localStorage = {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => void storage.set(key, value),
    removeItem: (key: string) => void storage.delete(key),
  };
  Object.defineProperty(globalThis, "window", {
    value: { localStorage, dispatchEvent: (event: Event) => events.push(event.type) },
    configurable: true,
    writable: true,
  });
}

async function load() {
  jest.resetModules();
  process.env.NEXT_PUBLIC_API_BASE_URL = "http://api.test";
  const knowledge: typeof KnowledgeModule = await import("@/lib/knowledge");
  const http = await import("@/lib/http");
  return { ...knowledge, ApiError: http.ApiError };
}

beforeEach(() => {
  withWindow();
  fetchMock = jest.fn();
  global.fetch = fetchMock;
});

afterAll(() => {
  delete (globalThis as { window?: unknown }).window;
});

describe("validateQuestion", () => {
  it("limpia los espacios de los extremos", async () => {
    const { validateQuestion } = await load();
    expect(validateQuestion("  ¿Cuál es la ventana de devolución?  ")).toEqual({
      question: "¿Cuál es la ventana de devolución?",
      error: null,
    });
  });

  it.each(["", "   ", "\n\t"])("rechaza la pregunta vacía %p", async (text) => {
    const { validateQuestion, EMPTY_QUESTION_MESSAGE } = await load();
    expect(validateQuestion(text)).toEqual({ question: null, error: EMPTY_QUESTION_MESSAGE });
  });

  it("rechaza una pregunta más larga que el límite de la API", async () => {
    const { validateQuestion, TOO_LONG_MESSAGE, MAX_QUESTION_CHARS } = await load();
    expect(validateQuestion("a".repeat(MAX_QUESTION_CHARS)).error).toBeNull();
    expect(validateQuestion("a".repeat(MAX_QUESTION_CHARS + 1)).error).toBe(TOO_LONG_MESSAGE);
  });
});

describe("askKnowledge", () => {
  it("envía solo la pregunta, con el Bearer de la sesión, y devuelve el texto de answer", async () => {
    const { askKnowledge } = await load();
    fetchMock.mockResolvedValue(json(200, { answer: "  30 días desde la entrega.\n\nFuente: Política de Devoluciones " }));

    const answer = await askKnowledge("  ¿Cuál es la ventana de devolución estándar?  ");

    expect(answer).toBe("30 días desde la entrega.\n\nFuente: Política de Devoluciones");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://api.test/knowledge/query");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ question: "¿Cuál es la ventana de devolución estándar?" });
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer token-de-prueba");
  });

  it("no llama a la API con una pregunta vacía", async () => {
    const { askKnowledge, knowledgeErrorMessage, EMPTY_QUESTION_MESSAGE } = await load();
    const error = await askKnowledge("   ").catch((e: unknown) => e);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(knowledgeErrorMessage(error)).toBe(EMPTY_QUESTION_MESSAGE);
  });

  it.each([{}, { answer: "" }, { answer: 42 }, ["respuesta"], null])(
    "una respuesta 200 sin answer de texto es un error legible (%p)",
    async (body) => {
      const { askKnowledge, knowledgeErrorMessage, UNEXPECTED_RESPONSE_MESSAGE } = await load();
      fetchMock.mockResolvedValue(json(200, body));
      const error = await askKnowledge("¿Pregunta?").catch((e: unknown) => e);
      expect(knowledgeErrorMessage(error)).toBe(UNEXPECTED_RESPONSE_MESSAGE);
    }
  );

  it("muestra el 503 que redacta la API (sin detalles internos)", async () => {
    const { askKnowledge, knowledgeErrorMessage } = await load();
    const detail = "El asistente de conocimiento no está disponible en este momento. Inténtalo de nuevo más tarde.";
    fetchMock.mockResolvedValue(json(503, { detail }));
    const error = await askKnowledge("¿Pregunta?").catch((e: unknown) => e);
    expect(knowledgeErrorMessage(error)).toBe(detail);
  });

  it("un 500 se sustituye por un mensaje genérico", async () => {
    const { askKnowledge, knowledgeErrorMessage } = await load();
    fetchMock.mockResolvedValue(json(500, { detail: "Error interno del servidor." }));
    const error = await askKnowledge("¿Pregunta?").catch((e: unknown) => e);
    expect(knowledgeErrorMessage(error)).toBe(
      "No se ha podido consultar la base de conocimiento por un problema del servidor. Inténtalo de nuevo en unos minutos."
    );
  });

  it("un 422 de la API se traduce al español", async () => {
    const { askKnowledge, knowledgeErrorMessage } = await load();
    fetchMock.mockResolvedValue(
      json(422, {
        detail: [{ type: "string_too_short", loc: ["body", "question"], msg: "String should have at least 1 character" }],
      })
    );
    const error = await askKnowledge("¿Pregunta?").catch((e: unknown) => e);
    expect(knowledgeErrorMessage(error)).toBe("Revisa los datos y vuelve a intentarlo.");
  });

  it("un 401 cierra la sesión y pide volver a entrar", async () => {
    const { askKnowledge, knowledgeErrorMessage } = await load();
    fetchMock.mockResolvedValue(json(401, { detail: "Token no válido." }));
    const error = await askKnowledge("¿Pregunta?").catch((e: unknown) => e);
    expect(storage.has(TOKEN_KEY)).toBe(false);
    expect(events).toContain(UNAUTHORIZED_EVENT);
    expect(knowledgeErrorMessage(error)).toBe("Tu sesión ha caducado. Vuelve a iniciar sesión.");
  });

  it("sin conexión con la API devuelve un mensaje de conexión, no una respuesta vacía", async () => {
    const { askKnowledge, knowledgeErrorMessage } = await load();
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const error = await askKnowledge("¿Pregunta?").catch((e: unknown) => e);
    expect(knowledgeErrorMessage(error)).toMatch(/No se pudo conectar con la API de TrackFlow/);
  });
});
