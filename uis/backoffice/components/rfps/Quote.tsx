import type { Evidence } from "@/types/rfps";

/** La cita literal del documento en la que se apoya un dato, con el bloque del que sale. */
export function Quote({ evidence }: { evidence: Evidence }) {
  return (
    <blockquote className="mt-1 border-l-2 border-slate-300 pl-3 text-sm break-words text-slate-600">
      «{evidence.quote.replace(/\s+/g, " ")}»
      <span className="ml-1 text-xs text-slate-500">
        {evidence.section ? `${evidence.section} · ` : ""}bloque {evidence.block_id}
      </span>
    </blockquote>
  );
}
