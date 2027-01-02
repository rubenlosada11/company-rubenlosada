"use client";

import Link from "next/link";
import { useState } from "react";

import { SelectorFichero } from "@/components/SelectorFichero";
import { pdfProblem, rfpErrorMessage, rfpsApi } from "@/lib/rfps";

type Outcome = { kind: "error"; message: string } | { kind: "sent"; ticketId: string; filename: string };

interface RfpUploadProps {
  /** Se ha intentado subir un documento: puede haber una solicitud nueva, también si no se pudo encolar. */
  onSent: () => void;
}

export function RfpUpload({ onSent }: RfpUploadProps) {
  const [file, setFile] = useState<File | null>(null);
  const [sending, setSending] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  function choose(next: File | null) {
    if (!next) return; // se ha cerrado el diálogo sin elegir
    const problem = pdfProblem(next);
    setFile(problem ? null : next);
    setOutcome(problem ? { kind: "error", message: `${next.name}: ${problem}` } : null);
  }

  async function send(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending) return;
    if (!file) {
      setOutcome({ kind: "error", message: "Selecciona un PDF antes de enviarlo." });
      return;
    }
    setSending(true);
    setOutcome(null);
    try {
      const { ticket_id: ticketId } = await rfpsApi.upload(file);
      setOutcome({ kind: "sent", ticketId, filename: file.name });
      setFile(null);
    } catch (error) {
      setOutcome({ kind: "error", message: rfpErrorMessage(error, "enviar el documento") });
    } finally {
      setSending(false);
      onSent();
    }
  }

  return (
    <form
      onSubmit={send}
      aria-label="Subir una solicitud"
      className="space-y-4 rounded-2xl border border-slate-200 bg-slate-50 p-5 sm:p-6"
    >
      <SelectorFichero
        archivo={file}
        tipos=".pdf,application/pdf"
        titulo="Arrastra aquí la solicitud en PDF"
        ayuda="o haz clic para seleccionarla · hasta 10 MB"
        deshabilitado={sending}
        onSeleccionar={choose}
      />
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="submit"
          disabled={sending}
          className="inline-flex min-h-11 items-center gap-2 rounded-full bg-blue-700 px-5 text-sm font-bold text-white shadow-sm transition hover:bg-blue-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700 disabled:cursor-wait disabled:opacity-70"
        >
          {sending ? (
            <span
              aria-hidden="true"
              className="h-4 w-4 animate-spin rounded-full border-2 border-current border-t-transparent"
            />
          ) : null}
          {sending ? "Enviando…" : "Enviar a analizar"}
        </button>
        <p className="text-sm text-slate-600">
          Puedes salir de esta página: el análisis sigue en el servidor y suele tardar menos de un minuto.
        </p>
      </div>
      <div aria-live="polite">
        {outcome?.kind === "error" ? (
          <p className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm break-words text-red-900">
            {outcome.message}
          </p>
        ) : null}
        {outcome?.kind === "sent" ? (
          <p className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm break-words text-emerald-950">
            <strong>{outcome.filename}</strong> se ha recibido y está en análisis.{" "}
            <Link href={`/rfps/${outcome.ticketId}`} className="font-bold underline">
              Ver el análisis
            </Link>
          </p>
        ) : null}
      </div>
    </form>
  );
}
