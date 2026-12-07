"use client";

import { useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import {
  EXAMPLE_QUESTIONS,
  MAX_QUESTION_CHARS,
  askKnowledge,
  knowledgeErrorMessage,
  validateQuestion,
} from "@/lib/knowledge";

interface Exchange {
  id: number;
  question: string;
  answer: string;
}

/**
 * Asistente de la base de conocimiento comercial (Hito 7). Envía la pregunta a `POST /knowledge/query` y muestra la
 * respuesta generada; las respuestas anteriores de la sesión quedan debajo, la más reciente primero.
 */
export function KnowledgeAssistant() {
  const fieldId = useId();
  const counterId = `${fieldId}-counter`;
  const errorId = `${fieldId}-error`;
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const nextId = useRef(1);

  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(false);
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [exchanges, setExchanges] = useState<Exchange[]>([]);

  async function submit(text: string) {
    if (loading) return;
    const checked = validateQuestion(text);
    if (checked.error !== null) {
      setError(checked.error);
      textareaRef.current?.focus();
      return;
    }
    setError(null);
    setLoading(true);
    setPendingQuestion(checked.question);
    try {
      const answer = await askKnowledge(checked.question);
      setExchanges((current) => [{ id: nextId.current++, question: checked.question, answer }, ...current]);
      setDraft("");
    } catch (failure) {
      // La pregunta se queda en el campo para reintentar sin volver a escribirla.
      setError(knowledgeErrorMessage(failure));
    } finally {
      setLoading(false);
      setPendingQuestion(null);
      textareaRef.current?.focus();
    }
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submit(draft);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Intro envía; Mayús + Intro, salto de línea.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submit(draft);
    }
  }

  function askExample(question: string) {
    setDraft(question);
    void submit(question);
  }

  const remaining = MAX_QUESTION_CHARS - draft.length;

  return (
    <div className="space-y-6">
      <form
        onSubmit={onSubmit}
        aria-busy={loading}
        className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
        noValidate
      >
        <label htmlFor={fieldId} className="block text-sm font-bold text-slate-900">
          Tu pregunta
        </label>
        <p className="mt-1 text-sm text-slate-600">
          SLA de entrega, devoluciones, transportistas o tarifas de almacenamiento. Intro para enviar, Mayús + Intro para
          un salto de línea.
        </p>
        <textarea
          id={fieldId}
          ref={textareaRef}
          rows={3}
          value={draft}
          maxLength={MAX_QUESTION_CHARS}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={onKeyDown}
          disabled={loading}
          aria-invalid={error !== null && !draft.trim()}
          aria-describedby={`${counterId}${error ? ` ${errorId}` : ""}`}
          placeholder="Ej.: ¿Qué transportista cubre mejor Aragón rural?"
          className="mt-3 w-full resize-y rounded-xl border border-slate-300 bg-white px-4 py-3 text-slate-900 placeholder:text-slate-400 focus:border-blue-700 focus:outline-2 focus:outline-offset-0 focus:outline-blue-700/30 disabled:bg-slate-50 disabled:text-slate-500"
        />
        <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <p id={counterId} className="text-xs text-slate-500">
            {remaining} caracteres disponibles
          </p>
          <button
            type="submit"
            disabled={loading}
            className="inline-flex min-h-11 items-center justify-center gap-2 rounded-full bg-blue-700 px-6 py-2.5 text-sm font-bold text-white transition hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700 disabled:cursor-wait disabled:bg-blue-700/80"
          >
            {loading ? (
              <>
                <span
                  aria-hidden="true"
                  className="size-4 animate-spin rounded-full border-2 border-white/40 border-t-white"
                />
                Consultando…
              </>
            ) : (
              "Preguntar"
            )}
          </button>
        </div>

        {error ? (
          <p id={errorId} role="alert" className="mt-4 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
            {error}
          </p>
        ) : null}

        <div className="mt-5 border-t border-slate-100 pt-4">
          <p className="text-xs font-bold tracking-[0.12em] text-slate-500 uppercase">Preguntas frecuentes</p>
          <ul className="mt-2 flex flex-wrap gap-2">
            {EXAMPLE_QUESTIONS.map((question) => (
              <li key={question}>
                <button
                  type="button"
                  disabled={loading}
                  onClick={() => askExample(question)}
                  className="rounded-full border border-slate-300 bg-white px-3 py-1.5 text-left text-xs font-semibold text-slate-700 transition hover:border-blue-700 hover:text-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {question}
                </button>
              </li>
            ))}
          </ul>
        </div>
      </form>

      <div aria-live="polite" className="space-y-4">
        {loading && pendingQuestion ? (
          <p
            role="status"
            className="flex items-center gap-3 rounded-2xl border border-slate-200 bg-white p-5 text-sm font-semibold text-slate-500 shadow-sm"
          >
            <span
              aria-hidden="true"
              className="size-4 animate-spin rounded-full border-2 border-slate-300 border-t-blue-700"
            />
            Buscando en la documentación y redactando la respuesta…
          </p>
        ) : null}

        {exchanges.length === 0 && !loading ? (
          <p className="rounded-2xl border border-dashed border-slate-300 p-5 text-sm text-slate-500">
            Aún no has hecho ninguna pregunta en esta sesión.
          </p>
        ) : null}

        {exchanges.map((exchange, index) => (
          <article
            key={exchange.id}
            aria-label={index === 0 ? "Respuesta más reciente" : "Respuesta anterior"}
            className={`rounded-2xl border bg-white p-5 shadow-sm sm:p-6 ${index === 0 ? "border-blue-200" : "border-slate-200"}`}
          >
            <p className="text-xs font-bold tracking-[0.12em] text-slate-500 uppercase">Pregunta</p>
            <p className="mt-1 font-semibold break-words text-slate-900">{exchange.question}</p>
            <p className="mt-4 text-xs font-bold tracking-[0.12em] text-blue-800 uppercase">Respuesta</p>
            <p className="mt-1 leading-relaxed break-words whitespace-pre-line text-slate-800">{exchange.answer}</p>
          </article>
        ))}
      </div>
    </div>
  );
}
