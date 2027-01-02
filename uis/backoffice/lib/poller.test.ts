import { createPoller, MAX_RETRY_DELAY_MS } from "@/lib/poller";

interface Pending {
  signal: AbortSignal;
  resolve: (value: string) => void;
  reject: (error: unknown) => void;
}

function setup(finalErrors: string[] = []) {
  const pending: Pending[] = [];
  const data: string[] = [];
  const errors: unknown[] = [];
  const poller = createPoller<string>({
    request: (signal) => new Promise((resolve, reject) => pending.push({ signal, resolve, reject })),
    onData: (value) => data.push(value),
    onError: (error) => errors.push(error),
    keepPolling: (value) => value !== "fin",
    isFinalError: (error) => finalErrors.includes(error as string),
    intervalMs: 1_000,
  });
  return { poller, pending, data, errors };
}

/** Deja que se resuelvan las promesas pendientes (los temporizadores están simulados). */
const settle = async () => {
  for (let i = 0; i < 5; i += 1) await Promise.resolve();
};

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

describe("createPoller", () => {
  it("no lanza otra petición hasta que termina la anterior", async () => {
    const { poller, pending, data } = setup();
    poller.refresh();
    jest.advanceTimersByTime(60_000);
    expect(pending).toHaveLength(1);

    pending[0].resolve("en curso");
    await settle();
    expect(data).toEqual(["en curso"]);
    jest.advanceTimersByTime(999);
    expect(pending).toHaveLength(1);
    jest.advanceTimersByTime(1);
    expect(pending).toHaveLength(2);
  });

  it("se para al llegar a un estado final", async () => {
    const { poller, pending, data } = setup();
    poller.refresh();
    pending[0].resolve("fin");
    await settle();
    jest.advanceTimersByTime(600_000);
    expect(data).toEqual(["fin"]);
    expect(pending).toHaveLength(1);
    expect(jest.getTimerCount()).toBe(0);
  });

  it("al parar cancela la petición, el temporizador y la respuesta tardía", async () => {
    const { poller, pending, data } = setup();
    poller.refresh();
    poller.stop();
    expect(pending[0].signal.aborted).toBe(true);
    pending[0].resolve("tarde");
    await settle();
    jest.advanceTimersByTime(600_000);
    expect(data).toEqual([]);
    expect(pending).toHaveLength(1);

    poller.refresh();
    pending[1].resolve("en curso");
    await settle();
    poller.stop();
    expect(jest.getTimerCount()).toBe(0);
  });

  it("al refrescar descarta la respuesta de la petición anterior", async () => {
    const { poller, pending, data } = setup();
    poller.refresh();
    poller.refresh();
    expect(pending[0].signal.aborted).toBe(true);
    pending[1].resolve("nueva");
    pending[0].resolve("antigua");
    await settle();
    expect(data).toEqual(["nueva"]);
  });

  it("tras un error espera cada vez más, hasta un máximo, y se recupera", async () => {
    const { poller, pending, data, errors } = setup();
    poller.refresh();
    const waits: number[] = [];
    for (let i = 0; i < 7; i += 1) {
      pending[i].reject("sin red");
      await settle();
      const before = Date.now();
      jest.advanceTimersToNextTimer();
      waits.push(Date.now() - before);
    }
    expect(waits).toEqual([2_000, 4_000, 8_000, 16_000, MAX_RETRY_DELAY_MS, MAX_RETRY_DELAY_MS, MAX_RETRY_DELAY_MS]);
    expect(errors).toHaveLength(7);

    pending[7].resolve("en curso");
    await settle();
    expect(data).toEqual(["en curso"]);
    jest.advanceTimersByTime(1_000);
    expect(pending).toHaveLength(9);
  });

  it("no insiste si el error no se arregla repitiendo", async () => {
    const { poller, pending, errors } = setup(["no existe"]);
    poller.refresh();
    pending[0].reject("no existe");
    await settle();
    expect(errors).toEqual(["no existe"]);
    expect(jest.getTimerCount()).toBe(0);
  });
});
