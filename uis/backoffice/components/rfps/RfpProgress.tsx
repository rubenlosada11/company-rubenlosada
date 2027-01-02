import { DEPARTMENT_LABELS, STEP_LABELS } from "@/lib/rfps";
import type { RfpTicketDetail, StepState } from "@/types/rfps";

const STEP_STATES: Record<StepState, { icon: string; label: string; className: string }> = {
  done: { icon: "✓", label: "Hecho", className: "border-emerald-700 bg-emerald-700 text-white" },
  current: { icon: "", label: "En marcha", className: "animate-pulse border-blue-700 bg-blue-100" },
  pending: { icon: "", label: "Pendiente", className: "border-slate-300 bg-white" },
  failed: { icon: "✕", label: "Ha fallado", className: "border-red-700 bg-red-700 text-white" },
  skipped: { icon: "–", label: "No hace falta", className: "border-slate-300 bg-slate-100 text-slate-500" },
};

const DEPARTMENT_STATES = { pending: "Pendiente", completed: "Hecho", failed: "Ha fallado" } as const;

/** Los pasos del análisis. «Hecho» significa que su resultado ya está guardado: no es una barra de progreso estimada. */
export function RfpProgress({ ticket }: { ticket: RfpTicketDetail }) {
  const queued = ticket.processing.state === "queued";
  return (
    <section aria-labelledby="progreso" className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 id="progreso" className="font-heading text-xl text-slate-900">
        Progreso del análisis
      </h2>
      <ol className="mt-4 space-y-3">
        {ticket.steps.map((step) => {
          // En la cola todavía no hay nada en marcha.
          const state = STEP_STATES[step.state === "current" && queued ? "pending" : step.state];
          return (
            <li key={step.id} data-step={step.id} data-state={step.state} className="flex gap-3">
              <span
                aria-hidden="true"
                className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-xs font-bold ${state.className}`}
              >
                {state.icon}
              </span>
              <div className="min-w-0 text-sm">
                <p className="font-semibold text-slate-900">
                  {STEP_LABELS[step.id]} <span className="font-normal text-slate-600">· {state.label}</span>
                </p>
                {step.id === "departments" && ticket.departments.length > 0 ? (
                  <ul className="mt-1 space-y-1 text-slate-600">
                    {ticket.departments.map((department) => (
                      <li key={department.department_id}>
                        {DEPARTMENT_LABELS[department.department_id]} ({department.owner}):{" "}
                        {DEPARTMENT_STATES[department.status]}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
