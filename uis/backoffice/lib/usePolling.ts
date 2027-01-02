import { useCallback, useEffect, useEffectEvent, useRef, useState } from "react";

import { createPoller, type Poller } from "@/lib/poller";

interface Settled<T> {
  key: string;
  data: T | null;
  error: string | null;
}

interface PollingOptions<T> {
  /** ¿Hay algo en marcha que pueda cambiar? Si no, se deja de consultar. */
  keepPolling: (data: T) => boolean;
  errorMessage: (error: unknown) => string;
  /** Errores que no se arreglan repitiendo la consulta (p. ej. un 404). */
  isFinalError: (error: unknown) => boolean;
  intervalMs: number;
}

export interface PollingState<T> {
  /** Últimos datos de esta clave. Se conservan si una consulta posterior falla. */
  data: T | null;
  /** Mensaje del último error, o `null` si la última consulta fue bien. */
  error: string | null;
  refresh: () => void;
}

/** Como `useApiRequest`, pero repite la petición mientras `keepPolling` lo pida. Al cambiar la clave, empieza de cero. */
export function usePolling<T>(
  key: string,
  request: (signal: AbortSignal) => Promise<T>,
  options: PollingOptions<T>
): PollingState<T> {
  const { intervalMs } = options;
  const [result, setResult] = useState<Settled<T> | null>(null);
  const poller = useRef<Poller | null>(null);

  const run = useEffectEvent(request);
  const keepPolling = useEffectEvent(options.keepPolling);
  const describeError = useEffectEvent(options.errorMessage);
  const isFinalError = useEffectEvent(options.isFinalError);

  useEffect(() => {
    const current = createPoller<T>({
      request: (signal) => run(signal),
      onData: (data) => setResult({ key, data, error: null }),
      onError: (error) => {
        const message = describeError(error);
        setResult((previous) => ({ key, data: previous?.key === key ? previous.data : null, error: message }));
      },
      keepPolling: (data) => keepPolling(data),
      isFinalError: (error) => isFinalError(error),
      intervalMs,
    });
    poller.current = current;
    current.refresh();
    return () => current.stop();
  }, [key, intervalMs]);

  const refresh = useCallback(() => poller.current?.refresh(), []);
  const shown = result?.key === key ? result : null;
  return { data: shown?.data ?? null, error: shown?.error ?? null, refresh };
}
