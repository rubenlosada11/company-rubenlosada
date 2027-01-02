import type { Metadata } from "next";

import { RfpInbox } from "@/components/rfps/RfpInbox";

export const metadata: Metadata = {
  title: "Solicitudes de propuesta | TrackFlow Tech",
  description: "Recepción de RFP en PDF: clasificación, departamentos que intervienen y qué tiene que pedirles Ventas.",
};

export default function RfpsPage() {
  return (
    <div className="mx-auto max-w-6xl space-y-8">
      <header>
        <p className="mb-3 text-xs font-bold tracking-[0.17em] text-blue-800 uppercase">
          TrackFlow Tech · Comercial y relación con clientes
        </p>
        <h1 className="font-heading text-3xl leading-tight tracking-tight text-slate-900 sm:text-4xl">
          Solicitudes de propuesta
        </h1>
        <p className="mt-3 max-w-3xl text-slate-600">
          Sube la RFP que ha enviado una marca. El análisis comprueba que lo sea, extrae sus datos y te dice qué tienes que
          pedir a cada departamento, a quién y qué falta por preguntar al cliente.
        </p>
      </header>
      <RfpInbox />
    </div>
  );
}
