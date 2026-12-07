import type { Metadata } from "next";

import { KnowledgeAssistant } from "@/components/knowledge/KnowledgeAssistant";

export const metadata: Metadata = {
  title: "Base de conocimiento | TrackFlow Tech",
  description:
    "Asistente del equipo Comercial: respuestas sobre SLA de entrega, devoluciones, transportistas y tarifas de almacenamiento a partir de la documentación interna.",
};

export default function KnowledgePage() {
  return (
    <div className="mx-auto max-w-4xl space-y-8">
      <header>
        <p className="mb-3 text-xs font-bold tracking-[0.17em] text-blue-800 uppercase">
          TrackFlow Tech · Comercial y relación con clientes
        </p>
        <h1 className="font-heading text-3xl leading-tight tracking-tight text-slate-900 sm:text-4xl">
          Base de conocimiento comercial
        </h1>
        <p className="mt-3 max-w-3xl text-slate-600">
          Pregunta como lo harías en una llamada con una marca: el asistente busca en la documentación interna (SLA de
          entrega, política de devoluciones, cobertura de transportistas y tarifas de almacenamiento) y redacta la
          respuesta con sus datos exactos. Si la documentación no lo cubre, te lo dice en lugar de inventar.
        </p>
        <p className="mt-3 max-w-3xl text-sm text-slate-500">
          Las respuestas las genera un modelo de IA. Cualquier descuento, excepción o condición fuera de los acuerdos
          estándar sigue necesitando la aprobación correspondiente antes de comprometerla con el cliente.
        </p>
      </header>
      <KnowledgeAssistant />
    </div>
  );
}
