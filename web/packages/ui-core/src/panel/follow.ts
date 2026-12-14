/** What a panel does with its host's messages (the VS Code editor panel, VSC-06; the JupyterLab panels,
 * NB-04, NB-05): `show` opens a screen (a command such as Show in graph), `follow` is the editor's cursor
 * or the notebook's active cell on a symbol, which the graph follows while following is on. */

export type HostMessage = { kind: "show"; ws: string; to: string } | { kind: "follow"; ws: string; symbol: string };

export function isHostMessage(m: unknown): m is HostMessage {
  if (!m || typeof m !== "object") return false;
  const x = m as Record<string, unknown>;
  if (typeof x.ws !== "string") return false;
  return (x.kind === "show" && typeof x.to === "string") || (x.kind === "follow" && typeof x.symbol === "string");
}

/**
 * Where the panel goes for a message, or null to stay. `show` always goes where it says. `follow` moves
 * the graph to the symbol only while following is on and the graph is showing, keeping its other search
 * parameters (the inspector tab, the zoom); on another screen, or on the symbol already, it stays.
 */
export function destination(
  m: HostMessage,
  at: { pathname: string; search: Record<string, unknown> },
  following: boolean,
): string | null {
  if (m.kind === "show") return m.to;
  if (!following || at.pathname !== "/explorer" || at.search.symbol === m.symbol) return null;
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(at.search)) if (typeof v === "string" && k !== "symbol") search.set(k, v);
  search.set("symbol", m.symbol);
  return `/explorer?${search.toString()}`;
}

/**
 * Applies one message from the host: an answer or socket frame goes to the bridge, if the host has one; a `show`
 * or `follow` that moves the panel switches to its workspace and pushes its screen. Returns where it
 * went, or null.
 */
export function onHostMessage(
  data: unknown,
  panel: {
    bridge?: { receive(m: unknown): boolean };
    location: () => { pathname: string; search: Record<string, unknown> };
    following: () => boolean;
    choose: (ws: string) => void;
    push: (to: string) => void;
  },
): string | null {
  if (panel.bridge?.receive(data) || !isHostMessage(data)) return null;
  const to = destination(data, panel.location(), panel.following());
  if (!to) return null;
  panel.choose(data.ws);
  panel.push(to);
  return to;
}
