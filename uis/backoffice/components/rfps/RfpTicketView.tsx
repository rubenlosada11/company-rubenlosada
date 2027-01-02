"use client";

import { useState } from "react";

import { LoadErrorAlert } from "@/components/LoadErrorAlert";
import { RfpProgress } from "@/components/rfps/RfpProgress";
import { ClassificationPanel, DocumentPanel, RfpResultView } from "@/components/rfps/RfpResultView";
import { TicketStatusBadge } from "@/components/rfps/TicketStatusBadge";
import { fechaHora } from "@/lib/formato";
import { ApiError } from "@/lib/http";
import { DETAIL_INTERVAL_MS, isFinalError, isInProgress, rfpErrorMessage, rfpsApi } from "@/lib/rfps";
import { usePolling } from "@/lib/usePolling";
import type { RfpTicketDetail } from "@/types/rfps";

function loadError(error: unknown): string {
  // 422: lo que hay en la URL ni siquiera tiene forma de identificador.
  if (error instanceof ApiError && error.status === 422) return "No existe ninguna solicitud con ese identificador.";
  return rfpErrorMessage(error, "cargar la solicitud");
}

/** Una solicitud: consulta la API hasta que el análisis termina, falla o se queda parado. */
export function RfpTicketView({ ticketId }: { ticketId: string }) {
  const { data: ticket, error, refresh } = usePolling(ticketId, (signal) => rfpsApi.get(ticketId, signal), {
    keepPolling: isInProgress,
    errorMessage: loadError,
    isFinalError,
    intervalMs: DETAIL_INTERVAL_MS,
  });

  return (
    <div className="space-y-6">
      {error ? (
        <LoadErrorAlert title="No se ha podido cargar la solicitud." message={error} onRetry={refresh}>
          {ticket ? <p className="mt-1">Se muestra lo último que se cargó.</p> : null}
        </LoadErrorAlert>
      ) : null}
      {ticket ? (
        <Ticket ticket={ticket} onRetried={refresh} />
      ) : error ? null : (
        <p role="status" className="rounded-2xl border border-slate-200 bg-white p-5 text-sm text-slate-600 shadow-sm">
          Cargando la solicitud…
        </p>
      )}
    </div>
  );
}

function Ticket({ ticket, onRetried }: { ticket: RfpTicketDetail; onRetried: () => void }) {
  return (
    <>
      <header className="space-y-3">
        <h1 className="font-heading text-3xl leading-tight tracking-tight break-words text-slate-900">
          {ticket.client_name ?? ticket.filename}
        </h1>
        <div role="status">
          <TicketStatusBadge ticket={ticket} />
        </div>
        <p className="text-sm break-words text-slate-600">
          {ticket.client_name ? `${ticket.filename} · ` : ""}Recibida el {fechaHora(ticket.created_at)}
          {ticket.finished_at ? ` · Analizada el ${fechaHora(ticket.finished_at)}` : ""}
          <span className="block font-mono text-xs break-all text-slate-500">{ticket.ticket_id}</span>
        </p>
      </header>

      {ticket.status === "analizando" ? (
        <>
          <Problem ticket={ticket} onRetried={onRetried} />
          <RfpProgress ticket={ticket} />
        </>
      ) : null}

      {ticket.status === "descartado" ? (
        <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="font-heading text-xl text-slate-900">No es una solicitud de propuesta</h2>
          <p className="mt-2 text-slate-700">{ticket.discard_reason}</p>
          <p className="mt-2 text-sm text-slate-600">No se ha avisado a ningún departamento ni se ha analizado nada más.</p>
        </section>
      ) : null}

      {ticket.result ? <RfpResultView result={ticket.result} /> : null}
      {ticket.classification ? (
        <ClassificationPanel classification={ticket.classification} />
      ) : null}
      {ticket.document ? <DocumentPanel document={ticket.document} sizeBytes={ticket.size_bytes} /> : null}
    </>
  );
}

/** El análisis ha fallado o se ha quedado parado. La solicitud sigue abierta. */
function Problem({ ticket, onRetried }: { ticket: RfpTicketDetail; onRetried: () => void }) {
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string | null>(null);
  const { state, stalled, can_retry: canRetry, error_message: message } = ticket.processing;
  if (state !== "failed" && !stalled) return null;

  async function retry() {
    setRetrying(true);
    setRetryError(null);
    try {
      await rfpsApi.retry(ticket.ticket_id);
    } catch (error) {
      setRetryError(rfpErrorMessage(error, "reintentar el análisis"));
    } finally {
      setRetrying(false);
      onRetried();
    }
  }

  return (
    <div role="alert" className="rounded-2xl border border-red-200 bg-red-50 p-5 text-sm text-red-900">
      <p className="font-bold">{stalled ? "El análisis se ha quedado parado" : "El análisis no ha terminado"}</p>
      <p className="mt-1">
        {stalled ? "Lleva más de 20 minutos sin avanzar. Puede que el proceso que lo analiza no esté en marcha." : message}
      </p>
      {retryError ? <p className="mt-2 font-semibold">{retryError}</p> : null}
      {canRetry ? (
        <button
          type="button"
          onClick={retry}
          disabled={retrying}
          className="mt-3 min-h-11 rounded-full bg-red-800 px-5 text-sm font-bold text-white transition hover:bg-red-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-800 disabled:cursor-wait disabled:opacity-70"
        >
          {retrying ? "Reintentando…" : "Reintentar el análisis"}
        </button>
      ) : null}
    </div>
  );
}
