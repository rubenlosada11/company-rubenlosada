/**
 * Base de conocimiento comercial (Hito 7, `POST /knowledge/query` en services/api). Único punto del backoffice que
 * habla con ese endpoint: el componente usa `askKnowledge` y nunca llama a `fetch`.
 *
 * La interfaz solo envía la pregunta y muestra `answer`, el texto que redacta el modelo de generación a partir de la
 * documentación recuperada. No accede a Qdrant ni ve chunks ni puntuaciones: la API no los devuelve.
 */
import { ApiError, apiErrorMessage, http } from "@/lib/http";

/** Mismo límite que la API (`MAX_QUESTION_CHARS` en `services/api/app/routes/knowledge.py`). */
export const MAX_QUESTION_CHARS = 1000;

export const EMPTY_QUESTION_MESSAGE = "Escribe una pregunta antes de enviarla.";
export const TOO_LONG_MESSAGE = `La pregunta no puede superar los ${MAX_QUESTION_CHARS} caracteres.`;
export const UNEXPECTED_RESPONSE_MESSAGE =
  "El asistente ha devuelto una respuesta inesperada. Inténtalo de nuevo y, si se repite, avisa al equipo técnico.";

/** Preguntas de ejemplo del ticket (CONTEXT-training-rag.md §7) y de los cuatro documentos fuente. */
export const EXAMPLE_QUESTIONS = [
  "¿Cuál es la ventana de devolución estándar?",
  "¿Qué transportista cubre mejor Aragón rural?",
  "¿Podemos garantizar los plazos de entrega en Black Friday?",
  "¿Cuánto cuesta el almacenamiento en Zaragoza?",
] as const;

export interface KnowledgeAnswer {
  answer: string;
}

/** Valida la pregunta con las mismas reglas que la API. Devuelve la pregunta limpia o el mensaje de error. */
export function validateQuestion(text: string): { question: string; error: null } | { question: null; error: string } {
  const question = text.trim();
  if (!question) return { question: null, error: EMPTY_QUESTION_MESSAGE };
  if (question.length > MAX_QUESTION_CHARS) return { question: null, error: TOO_LONG_MESSAGE };
  return { question, error: null };
}

function isKnowledgeAnswer(value: unknown): value is KnowledgeAnswer {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as { answer?: unknown }).answer === "string" &&
    (value as { answer: string }).answer.trim().length > 0
  );
}

/** Envía la pregunta al endpoint y devuelve el texto de la respuesta generada. */
export async function askKnowledge(question: string): Promise<string> {
  const checked = validateQuestion(question);
  if (checked.error !== null) throw new ApiError(checked.error, 422);
  const body = await http.post<unknown>("/knowledge/query", { question: checked.question });
  if (!isKnowledgeAnswer(body)) throw new ApiError(UNEXPECTED_RESPONSE_MESSAGE, 200);
  return body.answer.trim();
}

/**
 * Mensaje para la interfaz. El 503 de este endpoint lo redacta la API en español y sin detalles internos («no está
 * disponible en este momento», «no está configurado»): se muestra tal cual. El resto, con el criterio común.
 */
export function knowledgeErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 503 && error.message.trim()) return error.message;
  if (error instanceof ApiError && error.status === 200) return error.message;
  return apiErrorMessage(error, "consultar la base de conocimiento");
}
