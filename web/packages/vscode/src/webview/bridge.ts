import type { SocketLike } from "@codeithax/api-client";

/** The webview's side of the bridge to the extension host (`../proxy.ts`): its `fetch` and its event
 * sockets post messages and wait for the host's answers, since a panel has no token and no network. */

export type Post = (message: unknown) => void;

/** The base URL the panel's API client is given. It names no real host: every request is posted to the
 * extension host by path, so only the path and query leave the webview. */
export const PANEL_BASE = "http://codeithax.panel";

type Pending = (answer: { status: number; contentType: string; body: string }) => void;

export class Bridge {
  private next = 1;
  private readonly waiting = new Map<number, Pending>();
  private readonly sockets = new Map<number, BridgeSocket>();

  constructor(private readonly post: Post) {}

  /** A `fetch` for the generated API client: the request's method, path, query, type and body go to the
   * host, and its answer comes back as a Response. */
  readonly fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const request = new Request(input, init);
    const url = new URL(request.url);
    const id = this.next++;
    const body = request.method === "GET" || request.method === "HEAD" ? undefined : await request.text();
    const contentType = request.headers.get("content-type") ?? undefined;
    const answer = await new Promise<Parameters<Pending>[0]>((resolve) => {
      this.waiting.set(id, resolve);
      this.post({
        kind: "fetch",
        id,
        method: request.method,
        path: url.pathname + url.search,
        ...(contentType ? { contentType } : {}),
        ...(body !== undefined ? { body } : {}),
      });
    });
    // A 204 or 304 can carry no body.
    const empty = answer.status === 204 || answer.status === 304;
    return new Response(empty ? null : answer.body, {
      status: answer.status,
      headers: answer.contentType ? { "Content-Type": answer.contentType } : {},
    });
  };

  /** An event socket for ui-core's live stream (`EventsContext`): the host opens a server socket for it
   * and relays frames both ways. The URL is ignored: the host knows the server. */
  readonly connect = (_url: string): SocketLike => {
    const id = this.next++;
    const socket = new BridgeSocket(id, this.post, () => this.sockets.delete(id));
    this.sockets.set(id, socket);
    this.post({ kind: "socket.open", id });
    return socket;
  };

  /** A message from the host: an answer to a request, or a frame for one of the sockets. Returns
   * whether it was one. */
  receive(message: unknown): boolean {
    if (!message || typeof message !== "object") return false;
    const m = message as {
      kind?: unknown;
      id?: unknown;
      status?: unknown;
      contentType?: unknown;
      body?: unknown;
      data?: unknown;
    };
    if (typeof m.id !== "number") return false;
    if (m.kind === "fetch") {
      const done = this.waiting.get(m.id);
      if (!done) return false;
      this.waiting.delete(m.id);
      done({
        status: typeof m.status === "number" ? m.status : 502,
        contentType: typeof m.contentType === "string" ? m.contentType : "",
        body: typeof m.body === "string" ? m.body : "",
      });
      return true;
    }
    const socket = this.sockets.get(m.id);
    if (!socket) return false;
    if (m.kind === "socket.open") socket.onopen?.();
    else if (m.kind === "socket.message" && typeof m.data === "string") socket.onmessage?.({ data: m.data });
    else if (m.kind === "socket.close") socket.closedByHost();
    else return false;
    return true;
  }
}

class BridgeSocket implements SocketLike {
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  private open = true;

  constructor(
    private readonly id: number,
    private readonly post: Post,
    private readonly forget: () => void,
  ) {}

  send(data: string): void {
    if (this.open) this.post({ kind: "socket.send", id: this.id, data });
  }

  close(): void {
    if (!this.open) return;
    this.open = false;
    this.forget();
    this.post({ kind: "socket.close", id: this.id });
  }

  /** The host's server socket closed: the live stream reconnects with a new socket. */
  closedByHost(): void {
    if (!this.open) return;
    this.open = false;
    this.forget();
    this.onclose?.();
  }
}
