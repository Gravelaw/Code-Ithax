import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { relative, sep } from "node:path";
import { ApiError, type components } from "@codeithax/api-client";
import * as vscode from "vscode";
import { ConnectError, Connection, type Starter } from "./connection.ts";
import { discoveryPath } from "./discovery.ts";
import { hoverMarkdown } from "./hover.ts";
import { type LensInfo, lensSymbols, type Place, symbolLenses } from "./lenses.ts";

type Where = { folder: vscode.WorkspaceFolder; path: string };
type SymbolLens = vscode.CodeLens & { symbolId?: string; slot?: number; where?: Where };

const LANGUAGES = ["python", "javascript", "javascriptreact", "typescript", "typescriptreact", "cpp", "c"];

/** Starts the server detached from the editor, in the user's home folder (never the project's). */
const start: Starter = (command, args) =>
  new Promise((resolve, reject) => {
    const child = spawn(command, args, { cwd: homedir(), detached: true, stdio: "ignore", windowsHide: true });
    child.once("error", reject);
    child.once("spawn", () => {
      child.unref();
      resolve();
    });
  });

/** A file of an open workspace folder, as the server names it: relative, with forward slashes. */
function where(uri: vscode.Uri): Where | null {
  if (uri.scheme !== "file") return null;
  const folder = vscode.workspace.getWorkspaceFolder(uri);
  if (!folder) return null;
  const path = relative(folder.uri.fsPath, uri.fsPath).split(sep).join("/");
  return path && !path.startsWith("../") ? { folder, path } : null;
}

export function activate(context: vscode.ExtensionContext): void {
  const settings = () => vscode.workspace.getConfiguration("codeithax");
  // inspect().globalValue: only the user's own settings may name a program to start (scope "machine").
  const startCommand = () => {
    const s = settings();
    if (!s.get<boolean>("server.start", true)) return null;
    return s.inspect<string[]>("server.command")?.globalValue ?? ["codeithax"];
  };
  const changed = new vscode.EventEmitter<void>();
  const connection = new Connection({
    discoveryFile: discoveryPath(),
    startCommand,
    start,
    onIndexed: () => {
      details.clear();
      changed.fire();
    },
  });
  const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left);
  status.command = "codeithax.reconnect";
  status.text = "$(type-hierarchy) Code-Ithax";
  status.show();
  let shownError = "";

  /** Runs a request; a lost or refused server shows in the status bar (and once as a message). */
  async function ask<T>(work: (client: Awaited<ReturnType<Connection["connect"]>>["client"]) => Promise<T>) {
    try {
      const server = await connection.connect();
      status.text = "$(type-hierarchy) Code-Ithax";
      status.tooltip = `Connected to Code-Ithax ${server.version} (API ${server.apiVersion}) on port ${server.port}`;
      return await work(server.client);
    } catch (e) {
      // Not indexed (yet), not a symbol, or a line the index does not have yet: nothing to show.
      if (e instanceof ApiError && (e.problem.status === 404 || e.problem.status === 400)) return null;
      // The server went away, or another one took its port with a new token: find it again next time.
      const refused = e instanceof ApiError && (e.problem.status === 401 || e.problem.status === 403);
      if (refused || !(e instanceof ApiError || e instanceof ConnectError)) connection.reset();
      const message = e instanceof Error ? e.message : String(e);
      status.text = "$(warning) Code-Ithax";
      status.tooltip = `${message}\nClick to reconnect.`;
      if (message !== shownError) {
        shownError = message;
        void vscode.window.showWarningMessage(message);
      }
      return null;
    }
  }

  type Data = [components["schemas"]["SymbolDetailOut"], components["schemas"]["LinkedTestOut"][]];
  const details = new Map<string, Promise<Data | null>>();
  // Keyed by workspace too: two folders of a multi-root workspace can hold the same symbol ID.
  const symbolData = (ws: string, id: string): Promise<Data | null> => {
    const key = `${ws}\u0000${id}`;
    let d = details.get(key);
    if (d === undefined) {
      d = ask(async (client) => {
        const query = { path: { ws }, query: { id } };
        const [symbol, tests] = await Promise.all([
          client.GET("/api/v1/ws/{ws}/symbol", { params: query }),
          client.GET("/api/v1/ws/{ws}/tests/for", { params: query }),
        ]);
        return symbol.data && tests.data ? ([symbol.data, tests.data.items] satisfies Data) : null;
      });
      details.set(key, d);
    }
    return d;
  };

  const toLocations = (w: Where, places: Place[]) =>
    places.map(
      (p) =>
        new vscode.Location(vscode.Uri.joinPath(w.folder.uri, p.path), new vscode.Position(Math.max(p.line - 1, 0), 0)),
    );
  const command = (lens: SymbolLens, info: LensInfo): vscode.Command =>
    info.places && info.places.length > 0 && lens.where
      ? {
          title: info.title,
          command: "editor.action.showReferences",
          arguments: [
            vscode.Uri.joinPath(lens.where.folder.uri, lens.where.path),
            lens.range.start,
            toLocations(lens.where, info.places),
          ],
        }
      : { title: info.title, command: "" };

  const lenses: vscode.CodeLensProvider = {
    onDidChangeCodeLenses: changed.event,
    async provideCodeLenses(document) {
      const w = where(document.uri);
      if (!w || !settings().get<boolean>("codeLens.enabled", true)) return [];
      details.clear();
      return (
        (await ask(async (client) => {
          const ws = await connection.workspace(w.folder.uri.fsPath);
          const params = { path: { ws }, query: { path: w.path } };
          const outline = (await client.GET("/api/v1/ws/{ws}/outline", { params })).data;
          const notes = (
            await client.GET("/api/v1/ws/{ws}/notes", {
              params: { path: { ws }, query: { prefix: w.path, status: "open" } },
            })
          ).data;
          const open = new Map<string, number>();
          for (const n of notes?.items ?? [])
            if (n.anchor_symbol) open.set(n.anchor_symbol, (open.get(n.anchor_symbol) ?? 0) + 1);
          return lensSymbols(outline?.items ?? []).flatMap(({ id, line }) => {
            const range = new vscode.Range(line - 1, 0, line - 1, 0);
            const slots = open.get(id) ? 4 : 3;
            return Array.from({ length: slots }, (_, slot) =>
              Object.assign(new vscode.CodeLens(range), { symbolId: id, slot, where: w, ws, notes: open.get(id) ?? 0 }),
            );
          });
        })) ?? []
      );
    },
    async resolveCodeLens(lens: SymbolLens & { ws?: string; notes?: number }) {
      if (!lens.symbolId || lens.slot === undefined || !lens.ws) return lens;
      const data = await symbolData(lens.ws, lens.symbolId);
      const info = data ? symbolLenses(data[0], data[1], lens.notes ?? 0)[lens.slot] : undefined;
      lens.command = info ? command(lens, info) : { title: "", command: "" };
      return lens;
    },
  };

  const hovers: vscode.HoverProvider = {
    async provideHover(document, position) {
      const w = where(document.uri);
      if (!w) return null;
      const text = await ask(async (client) => {
        const ws = await connection.workspace(w.folder.uri.fsPath);
        // The server counts columns in characters (code points); VS Code in UTF-16 units.
        const column = Array.from(document.lineAt(position.line).text.slice(0, position.character)).length + 1;
        const def = (
          await client.GET("/api/v1/ws/{ws}/definition", {
            params: { path: { ws }, query: { path: w.path, line: position.line + 1, column } },
          })
        ).data;
        if (!def?.symbol) return null;
        const data = await symbolData(ws, def.symbol.id);
        return data ? hoverMarkdown(def, data[0], data[1]) : null;
      });
      return text ? new vscode.Hover(new vscode.MarkdownString(text)) : null;
    },
  };

  context.subscriptions.push(
    status,
    changed,
    vscode.languages.registerCodeLensProvider(LANGUAGES, lenses),
    vscode.languages.registerHoverProvider(LANGUAGES, hovers),
    vscode.commands.registerCommand("codeithax.reconnect", () => {
      connection.reset();
      shownError = "";
      changed.fire();
    }),
    // The server re-indexes a saved file within a second (IDX-06); ask for fresh lenses after that.
    vscode.workspace.onDidSaveTextDocument(() => setTimeout(() => changed.fire(), 1500)),
  );
}

export function deactivate(): void {}
