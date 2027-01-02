import Link from "next/link";

import { LoadErrorAlert } from "@/components/LoadErrorAlert";
import { PageSection } from "@/components/PageSection";
import { TicketStatusBadge } from "@/components/rfps/TicketStatusBadge";
import { fechaHora } from "@/lib/formato";
import { classificationLabel, DEPARTMENT_LABELS } from "@/lib/rfps";
import type { RfpTicketList } from "@/types/rfps";

const BUTTON =
  "min-h-11 rounded-full border border-slate-300 bg-white px-4 text-sm font-bold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-50";

interface RfpListProps {
  page: RfpTicketList | null;
  error: string | null;
  onRefresh: () => void;
  onChangeOffset: (offset: number) => void;
}

export function RfpList({ page, error, onRefresh, onChangeOffset }: RfpListProps) {
  return (
    <PageSection id="solicitudes" title="Solicitudes recibidas">
      <div className="space-y-4">
        {error ? (
          <LoadErrorAlert title="No se han podido actualizar las solicitudes." message={error} onRetry={onRefresh}>
            {page ? <p className="mt-1">Se muestran las últimas que se cargaron.</p> : null}
          </LoadErrorAlert>
        ) : null}
        {!page ? (
          error ? null : (
            <p role="status" className="rounded-2xl border border-slate-200 bg-white p-5 text-sm text-slate-600 shadow-sm">
              Cargando las solicitudes…
            </p>
          )
        ) : page.items.length === 0 ? (
          <p className="rounded-2xl border border-slate-200 bg-white p-5 text-sm text-slate-600 shadow-sm">
            Todavía no se ha recibido ninguna solicitud. Sube la primera con el formulario de arriba.
          </p>
        ) : (
          <>
            <ul className="space-y-3">
              {page.items.map((ticket) => (
                <li key={ticket.ticket_id} data-ticket-id={ticket.ticket_id} data-status={ticket.status}>
                  <Link
                    href={`/rfps/${ticket.ticket_id}`}
                    className="block rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-blue-400 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
                      <div className="min-w-0">
                        <p className="font-semibold break-words text-slate-900">{ticket.client_name ?? ticket.filename}</p>
                        {ticket.client_name ? (
                          <p className="text-sm break-words text-slate-600">{ticket.filename}</p>
                        ) : null}
                      </div>
                      <TicketStatusBadge ticket={ticket} />
                    </div>
                    <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm text-slate-600">
                      <Detail label="Recibida">
                        <time dateTime={ticket.created_at}>{fechaHora(ticket.created_at)}</time>
                      </Detail>
                      <Detail label="Clasificación">{classificationLabel(ticket)}</Detail>
                      {ticket.departments_needed?.length ? (
                        <Detail label="Departamentos">
                          {ticket.departments_needed.map((id) => DEPARTMENT_LABELS[id]).join(", ")}
                        </Detail>
                      ) : null}
                      <Detail label="Identificador">
                        <span className="font-mono text-xs break-all">{ticket.ticket_id}</span>
                      </Detail>
                    </dl>
                  </Link>
                </li>
              ))}
            </ul>
            <Pages page={page} onChangeOffset={onChangeOffset} />
          </>
        )}
      </div>
    </PageSection>
  );
}

function Detail({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="inline font-semibold text-slate-700">{label}: </dt>
      <dd className="inline">{children}</dd>
    </div>
  );
}

function Pages({ page, onChangeOffset }: { page: RfpTicketList; onChangeOffset: (offset: number) => void }) {
  if (page.total <= page.limit) return null;
  const last = Math.min(page.offset + page.items.length, page.total);
  return (
    <nav aria-label="Páginas de solicitudes" className="flex flex-wrap items-center gap-3">
      <button
        type="button"
        className={BUTTON}
        disabled={page.offset === 0}
        onClick={() => onChangeOffset(Math.max(page.offset - page.limit, 0))}
      >
        Más recientes
      </button>
      <button type="button" className={BUTTON} disabled={last >= page.total} onClick={() => onChangeOffset(last)}>
        Más antiguas
      </button>
      <p className="text-sm text-slate-600">
        {page.offset + 1}–{last} de {page.total}
      </p>
    </nav>
  );
}
