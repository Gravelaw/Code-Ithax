/**
 * The extension host's side of a panel's bridge (VSC-06; architecture "VS Code extension": panels get
 * their data by message from the extension host, never by direct HTTP). The webview holds no token and
 * no network access: it posts each API request here, and the host sends it to the server with the token
 * and posts the answer back. Event sockets are relayed the same way, one server socket per panel socket.
 */

/** A request from a panel: an API path (with its query) under `/api/v1/`, a method, a body. */
export type FetchAsk = {
  kind: "fetch";
  id: number;
  method: string;
  path: string;
  contentType?: string;
  body?: string;
};

/** The server's answer, posted back to the panel. */
export type FetchAnswer = { kind: "fetch"; id: number; status: number; contentType: string; body: string };

const METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE"]);

/**
 * Whether a panel may ask for this: one of the API's methods on a path under `/api/v1/`, with no `..`
 * segment, scheme or host, so a panel can reach the API and nothing else (not `/launch`, which would sign
 * a browser in, nor another server).
 */
export function allowed(method: string, path: string): boolean {
  if (!METHODS.has(method)) return false;
  if (!path.startsWith("/api/v1/")) return false;
  const bare = path.split(/[?#]/, 1)[0] ?? "";
  if (bare.split("/").some((s) => s === ".." || s === ".") || bare.includes("\\") || bare.includes("//")) return false;
  // An encoded dot, slash or backslash would become a dot segment or a separator once the URL is parsed
  // (`%2e%2e` is `..`), so it is refused, and the parsed path must be the path given.
  if (/%(2e|2f|5c)/i.test(bare)) return false;
  return new URL(path, "http://127.0.0.1").pathname === bare;
}

/** Sends a panel's request to the server with `send` (the connection's signed-in fetch, given an API
 * path) and turns the answer into a message; a refused path is a 400 problem that never reaches it. */
export async function forward(
  ask: FetchAsk,
  send: (path: string, init: RequestInit) => Promise<Response>,
): Promise<FetchAnswer> {
  const problem = (status: number, detail: string): FetchAnswer => ({
    kind: "fetch",
    id: ask.id,
    status,
    contentType: "application/problem+json",
    body: JSON.stringify({ title: detail, status, detail }),
  });
  if (!allowed(ask.method, ask.path)) return problem(400, "A panel may only call the Code-Ithax API.");
  try {
    const r = await send(ask.path, {
      method: ask.method,
      ...(ask.contentType ? { headers: { "Content-Type": ask.contentType } } : {}),
      ...(ask.body !== undefined && ask.method !== "GET" ? { body: ask.body } : {}),
    });
    return {
      kind: "fetch",
      id: ask.id,
      status: r.status,
      contentType: r.headers.get("content-type") ?? "",
      body: await r.text(),
    };
  } catch (e) {
    return problem(502, `The Code-Ithax server did not answer: ${e instanceof Error ? e.message : String(e)}`);
  }
}
