import { randomBytes } from "node:crypto";
import * as vscode from "vscode";
import type { Server } from "./connection.ts";
import type { EventSocket } from "./live.ts";
import { type FetchAsk, forward } from "./proxy.ts";

/** What a panel opens on, or moves to: a workspace and a screen path with its search (`/explorer?symbol=`). */
export type Show = { ws: string; to: string };

/**
 * The Code-Ithax editor panel (VSC-06; architecture "VS Code extension", Panels): ui-core's graph, tests
 * with the Test map, and stats in a webview, which gets its data by message from the extension host
 * (`proxy.ts`), never by HTTP, and follows the editor's cursor. One panel at a time; a command brings it
 * forward and moves it.
 */
export class Panels {
  private panel: vscode.WebviewPanel | undefined;
  private ready = false;
  private queued: unknown[] = [];
  private readonly sockets = new Map<number, EventSocket>();
  /** Sockets of the current webview whose server socket is still being opened, and whether the webview
   * closed them meanwhile (then they are not opened at all). */
  private readonly pending = new Map<number, { closed: boolean }>();

  constructor(
    private readonly extensionUri: vscode.Uri,
    /** The connected server, connecting first if need be; null when none can be reached. */
    private readonly server: () => Promise<Server | null>,
    /** The server refused the token (401, 403) or did not answer: find or start it again next time. */
    private readonly stale: () => void = () => undefined,
  ) {}

  /** Whether a panel is open, so the cursor is worth following. */
  get open(): boolean {
    return this.panel !== undefined;
  }

  /** Opens the panel on a screen, or brings it forward and moves it there. */
  show(at: Show): void {
    if (this.panel) {
      this.panel.reveal(undefined, true);
      this.send({ kind: "show", ...at });
      return;
    }
    const dist = vscode.Uri.joinPath(this.extensionUri, "dist");
    const panel = vscode.window.createWebviewPanel(
      "codeithax.panel",
      "Code-Ithax",
      { viewColumn: vscode.ViewColumn.Beside, preserveFocus: true },
      { enableScripts: true, retainContextWhenHidden: true, localResourceRoots: [dist] },
    );
    this.panel = panel;
    this.ready = false;
    panel.webview.html = panelHtml({
      script: panel.webview.asWebviewUri(vscode.Uri.joinPath(dist, "webview.js")).toString(),
      style: panel.webview.asWebviewUri(vscode.Uri.joinPath(dist, "webview.css")).toString(),
      cspSource: panel.webview.cspSource,
      nonce: randomBytes(16).toString("base64"),
      at,
    });
    panel.webview.onDidReceiveMessage((m: unknown) => void this.receive(m));
    panel.onDidDispose(() => {
      this.panel = undefined;
      this.queued = [];
      for (const s of this.sockets.values()) s.close();
      this.sockets.clear();
      this.pending.clear();
    });
  }

  /** The editor's cursor is on a symbol: the graph follows it while the panel's Follow cursor is on. */
  follow(ws: string, symbol: string): void {
    this.send({ kind: "follow", ws, symbol });
  }

  dispose(): void {
    this.panel?.dispose();
  }

  private send(message: unknown): void {
    if (!this.panel) return;
    if (this.ready) void this.panel.webview.postMessage(message);
    else this.queued.push(message);
  }

  /** A message from the webview: it is ready, or asks for an API request or an event socket. */
  private async receive(message: unknown): Promise<void> {
    if (!message || typeof message !== "object") return;
    const m = message as { kind?: unknown; id?: unknown; data?: unknown };
    if (m.kind === "ready") {
      this.ready = true;
      for (const q of this.queued.splice(0)) void this.panel?.webview.postMessage(q);
      return;
    }
    if (typeof m.id !== "number") return;
    const id = m.id;
    // Answers go to the webview that asked: a panel closed (and maybe another opened) while the server
    // was being reached gets nothing, and its sockets are not opened.
    const panel = this.panel;
    const post = (reply: unknown) => {
      if (panel && this.panel === panel) void panel.webview.postMessage(reply);
    };
    if (m.kind === "fetch") {
      const server = await this.server().catch(() => null);
      const answer = await forward(message as FetchAsk, async (path, init) => {
        if (!server) throw new Error("no server is connected");
        try {
          const r = await server.request(path, init);
          if (r.status === 401 || r.status === 403) this.stale();
          return r;
        } catch (e) {
          this.stale();
          throw e;
        }
      });
      post(answer);
    } else if (m.kind === "socket.open") {
      const wait = { closed: false };
      this.pending.set(id, wait);
      const server = await this.server().catch(() => null);
      // A panel closed meanwhile has dropped its pending sockets; a new panel's ids are its own.
      if (!panel || this.panel !== panel) return;
      if (this.pending.get(id) === wait) this.pending.delete(id);
      if (wait.closed) return;
      if (!server) return post({ kind: "socket.close", id });
      const s = server.openEvents();
      this.sockets.set(id, s);
      s.onopen = () => post({ kind: "socket.open", id });
      s.onmessage = (ev) => post({ kind: "socket.message", id, data: String(ev.data) });
      s.onclose = () => {
        if (this.sockets.delete(id)) post({ kind: "socket.close", id });
      };
    } else if (m.kind === "socket.send" && typeof m.data === "string") {
      this.sockets.get(id)?.send(m.data);
    } else if (m.kind === "socket.close") {
      const s = this.sockets.get(id);
      const wait = this.pending.get(id);
      if (wait) wait.closed = true;
      this.sockets.delete(id);
      s?.close();
    }
  }
}

const attr = (s: string) => s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");

/**
 * The panel's page. Its content security policy lets in only the extension's own script (by nonce),
 * styles and fonts, and no network at all (`connect-src 'none'`): every request goes by message.
 * Inline styles are allowed because the views position graph boxes with style attributes.
 */
export function panelHtml(o: { script: string; style: string; cspSource: string; nonce: string; at: Show }): string {
  const csp = [
    "default-src 'none'",
    `img-src ${o.cspSource} data:`,
    `font-src ${o.cspSource}`,
    `style-src ${o.cspSource} 'unsafe-inline'`,
    `script-src 'nonce-${o.nonce}'`,
    "connect-src 'none'",
  ].join("; ");
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${attr(csp)}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="${attr(o.style)}">
<title>Code-Ithax</title>
</head>
<body>
<div id="root" data-ws="${attr(o.at.ws)}" data-to="${attr(o.at.to)}"></div>
<script nonce="${attr(o.nonce)}" src="${attr(o.script)}"></script>
</body>
</html>`;
}
