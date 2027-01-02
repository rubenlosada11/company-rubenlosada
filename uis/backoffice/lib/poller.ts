/**
 * Consulta repetida a la API mientras algo está en marcha, sin React (ver `usePolling`).
 *
 * - Nunca hay dos peticiones a la vez: la siguiente se programa cuando la anterior ha terminado.
 * - Se para sola cuando `keepPolling` dice que ya no hay nada que esperar, y con `stop` al desmontar.
 * - Una respuesta que llega después de `stop` o de `refresh` se ignora.
 * - Tras un error sigue intentándolo, cada vez más espaciado, salvo que repetir no cambie nada (`isFinalError`).
 */
export const MAX_RETRY_DELAY_MS = 30_000;

interface PollerOptions<T> {
  request: (signal: AbortSignal) => Promise<T>;
  onData: (data: T) => void;
  onError: (error: unknown) => void;
  keepPolling: (data: T) => boolean;
  isFinalError: (error: unknown) => boolean;
  intervalMs: number;
}

export interface Poller {
  /** Consulta ahora y sigue desde ahí. También arranca la consulta. */
  refresh: () => void;
  stop: () => void;
}

export function createPoller<T>(options: PollerOptions<T>): Poller {
  let controller: AbortController | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let failures = 0;

  function stop() {
    clearTimeout(timer);
    controller?.abort();
  }

  async function run() {
    stop();
    const current = new AbortController();
    controller = current;
    let delay: number | null = null;
    try {
      const data = await options.request(current.signal);
      if (current.signal.aborted) return;
      failures = 0;
      options.onData(data);
      if (options.keepPolling(data)) delay = options.intervalMs;
    } catch (error) {
      if (current.signal.aborted) return;
      failures += 1;
      options.onError(error);
      if (!options.isFinalError(error)) delay = Math.min(options.intervalMs * 2 ** failures, MAX_RETRY_DELAY_MS);
    }
    if (delay !== null && !current.signal.aborted) timer = setTimeout(run, delay);
  }

  return { refresh: () => void run(), stop };
}
