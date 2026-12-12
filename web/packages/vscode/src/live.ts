/** The parts of a WebSocket the event listener uses (the global one, or a fake in tests). */
export type EventSocket = {
  onopen: (() => void) | null;
  onmessage: ((message: { data: unknown }) => void) | null;
  onclose: (() => void) | null;
  send(data: string): void;
  close(): void;
};

/**
 * Listens to the server's events (`/api/v1/events`, ADR-19) and passes each event's type on (VSC-05:
 * notes kept in sync). `open` gives a socket to the connected server, or null while there is none; a
 * closed socket is opened again after `retryMs`. A `hello` (also after a reconnect, when events may
 * have been missed) and a `resync` are passed on too, so the listener reads everything again.
 */
export function listen(
  open: () => Promise<EventSocket | null>,
  onEvent: (type: string) => void,
  retryMs = 5000,
): { dispose(): void } {
  let disposed = false;
  let socket: EventSocket | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const later = () => {
    if (!disposed) timer = setTimeout(() => void start(), retryMs);
  };
  async function start(): Promise<void> {
    const s = await open().catch(() => null);
    if (disposed) return s?.close();
    if (!s) return later();
    socket = s;
    s.onopen = () => s.send(JSON.stringify({ type: "hello" }));
    s.onmessage = (message) => {
      let type: unknown;
      try {
        type = (JSON.parse(String(message.data)) as { type?: unknown }).type;
      } catch {
        return;
      }
      if (typeof type === "string") onEvent(type);
    };
    s.onclose = () => {
      if (socket === s) socket = null;
      later();
    };
  }
  void start();
  return {
    dispose() {
      disposed = true;
      clearTimeout(timer);
      socket?.close();
    },
  };
}
