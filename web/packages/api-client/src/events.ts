// Server events over the WebSocket (ADR-19): hello first, then events with a sequence number.
// On reconnect the stream sends `since` so the server replays what was missed, or answers
// `resync` when the gap is too old, in which case the caller refetches everything.

export type ServerEvent = {
  seq: number;
  type: string; // "index.updated", "watch.state", "job.progress", ...
  workspace: string | null;
  data: Record<string, unknown>;
  at: string;
};

export type StreamStatus = "connecting" | "live" | "reconnecting";

/** The parts of the browser WebSocket the stream uses, so tests can pass a fake. */
export type SocketLike = {
  send(data: string): void;
  close(): void;
  onopen: (() => void) | null;
  onmessage: ((ev: { data: string }) => void) | null;
  onclose: (() => void) | null;
};

export type EventStreamOptions = {
  url?: string;
  connect?: (url: string) => SocketLike;
  onEvent: (event: ServerEvent) => void;
  onResync: () => void;
  onStatus?: (status: StreamStatus) => void;
  /** Delays between reconnect attempts, in ms; the last one repeats. */
  backoff?: number[];
};

function defaultUrl(): string {
  const { protocol, host } = window.location;
  return `${protocol === "https:" ? "wss" : "ws"}://${host}/api/v1/events`;
}

/** Opens the event stream and keeps it open until `close()`. Authentication is the /launch cookie. */
export function openEventStream(opts: EventStreamOptions): { close: () => void } {
  const backoff = opts.backoff ?? [500, 1000, 2000, 5000];
  const connect = opts.connect ?? ((url: string) => new WebSocket(url) as unknown as SocketLike);
  let lastSeq: number | undefined;
  let attempt = 0;
  let closed = false;
  let socket: SocketLike | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const open = () => {
    opts.onStatus?.(attempt === 0 ? "connecting" : "reconnecting");
    const s = connect(opts.url ?? defaultUrl());
    socket = s;
    s.onopen = () => s.send(JSON.stringify({ type: "hello", ...(lastSeq === undefined ? {} : { since: lastSeq }) }));
    s.onmessage = (msg) => {
      let m: { type?: string; seq?: number } & Partial<ServerEvent>;
      try {
        m = JSON.parse(msg.data);
      } catch {
        return;
      }
      if (m.type === "hello") {
        attempt = 0;
        if (lastSeq === undefined && typeof m.seq === "number") lastSeq = m.seq;
        opts.onStatus?.("live");
      } else if (m.type === "resync") {
        if (typeof m.seq === "number") lastSeq = m.seq;
        opts.onResync();
      } else if (m.type !== "response" && typeof m.seq === "number") {
        // Events arrive as {type: <event type>, seq, workspace, data, at}: the server spreads the
        // event over its envelope, so the event's own type replaces "event".
        lastSeq = m.seq;
        opts.onEvent({
          seq: m.seq,
          type: String(m.type ?? ""),
          workspace: m.workspace ?? null,
          data: m.data ?? {},
          at: m.at ?? "",
        });
      }
    };
    s.onclose = () => {
      if (closed) return;
      const delay = backoff[Math.min(attempt, backoff.length - 1)] ?? 5000;
      attempt += 1;
      opts.onStatus?.("reconnecting");
      timer = setTimeout(open, delay);
    };
  };
  open();
  return {
    close: () => {
      closed = true;
      if (timer) clearTimeout(timer);
      socket?.close();
    },
  };
}
