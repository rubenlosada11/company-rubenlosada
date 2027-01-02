import { Badge } from "@/components/Badge";
import { processingNote, STATUS_LABELS, STATUS_TONES } from "@/lib/rfps";
import type { RfpTicketSummary } from "@/types/rfps";

/** El estado del ticket y, aparte, el problema técnico si lo hay. */
export function TicketStatusBadge({ ticket }: { ticket: Pick<RfpTicketSummary, "status" | "processing"> }) {
  const note = processingNote(ticket);
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Badge tone={STATUS_TONES[ticket.status]}>{STATUS_LABELS[ticket.status]}</Badge>
      {note ? (
        <span className={`text-xs font-semibold ${note.problem ? "text-red-700" : "text-slate-600"}`}>{note.text}</span>
      ) : null}
    </span>
  );
}
