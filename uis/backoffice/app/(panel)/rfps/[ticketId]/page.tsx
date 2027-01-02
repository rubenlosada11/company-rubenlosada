import type { Metadata } from "next";
import Link from "next/link";

import { RfpTicketView } from "@/components/rfps/RfpTicketView";

export const metadata: Metadata = {
  title: "Análisis de una solicitud | TrackFlow Tech",
  description: "Estado y resultado del análisis de una solicitud de propuesta.",
};

export default async function RfpPage({ params }: { params: Promise<{ ticketId: string }> }) {
  const { ticketId } = await params;
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <Link href="/rfps" className="inline-flex min-h-11 items-center text-sm font-bold text-blue-800 hover:underline">
        ← Todas las solicitudes
      </Link>
      <RfpTicketView ticketId={ticketId} />
    </div>
  );
}
