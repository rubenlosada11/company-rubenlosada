"use client";

import { useState } from "react";

import { RfpList } from "@/components/rfps/RfpList";
import { RfpUpload } from "@/components/rfps/RfpUpload";
import { isFinalError, isInProgress, LIST_INTERVAL_MS, rfpErrorMessage, rfpsApi } from "@/lib/rfps";
import { usePolling } from "@/lib/usePolling";

/** Subida y listado. El listado se actualiza solo mientras haya algún análisis en marcha. */
export function RfpInbox() {
  const [offset, setOffset] = useState(0);
  const list = usePolling(`${offset}`, (signal) => rfpsApi.list(offset, signal), {
    keepPolling: (page) => page.items.some(isInProgress),
    errorMessage: (error) => rfpErrorMessage(error, "cargar las solicitudes"),
    isFinalError,
    intervalMs: LIST_INTERVAL_MS,
  });

  /** La nueva es la primera de la lista: si se está viendo otra página, se vuelve a la primera. */
  function showNewest() {
    if (offset === 0) list.refresh();
    else setOffset(0);
  }

  return (
    <div className="space-y-10">
      <RfpUpload onSent={showNewest} />
      <RfpList page={list.data} error={list.error} onRefresh={list.refresh} onChangeOffset={setOffset} />
    </div>
  );
}
