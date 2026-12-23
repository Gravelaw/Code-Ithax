import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { relative, sep } from "node:path";
import { ApiError, type components } from "@codeithax/api-client";
import { runnable } from "@codeithax/ui-core/views/explorer/runnable.ts";
import * as vscode from "vscode";
import { ConnectError, Connection, type Server } from "./connection.ts";
import { discoveryPath } from "./discovery.ts";
import { dotIcon, gutterMarks, type Page, symbolPage } from "./gutter.ts";
import { hoverMarkdown } from "./hover.ts";
import { LANGUAGES, type LensInfo, lensSymbols, type Place, symbolLenses } from "./lenses.ts";
import { listen } from "./live.ts";
import { type Answer, askModel } from "./models.ts";
import { flatten, LIVE_EVENTS, noteAuthor, noteLabel, noteLine, symbolAt } from "./notes.ts";
import { Panels } from "./panel.ts";
import { makeStarter, serverEnv } from "./starter.ts";
import { outcome, type Test, testCovers, testLabel, testsByFile } from "./testing.ts";

type Where = { folder: vscode.WorkspaceFolder; path: string };
type SymbolLens = vscode.CodeLens & { symbolId?: string; slot?: number; where?: Where };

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
    start: makeStarter(spawn, process.env, homedir()),
    onIndexed: () => refreshAll(),
  });
  const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left);
  status.command = "codeithax.reconnect";
  status.text = "$(type-hierarchy) Code-Ithax";
  status.show();
  let shownError = "";
  let refresh: ReturnType<typeof setTimeout> | undefined;

  /** Runs a request; a lost or refused server shows in the status bar (and once as a message). */
  async function ask<T>(work: (client: Server["client"], server: Server) => Promise<T>) {
    try {
      const server = await connection.connect();
      status.text = "$(type-hierarchy) Code-Ithax";
      status.tooltip = `Connected to Code-Ithax ${server.version} (API ${server.apiVersion}) on port ${server.port}`;
      return await work(server.client, server);
    } catch (e) {
      // Not indexed (yet), not a symbol, or a line the index does not have yet: nothing to show.
      if (e instanceof ApiError && (e.problem.status === 404 || e.problem.status === 400)) return null;
      // A folder that is not trusted, or a tool its policy denies: said once, the connection kept.
      if (e instanceof ApiError && (e.problem.code === "untrusted_workspace" || e.problem.code === "policy_denied")) {
        if (e.message !== shownError) {
          shownError = e.message;
          void vscode.window.showWarningMessage(`Code-Ithax: ${e.message}`);
        }
        return null;
      }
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

  // Gutter marks (VSC-03): test status at each function's first line, open notes, unreached lines.
  const marks = {
    failing: vscode.window.createTextEditorDecorationType({ gutterIconPath: vscode.Uri.parse(dotIcon("#e5484d")) }),
    passing: vscode.window.createTextEditorDecorationType({ gutterIconPath: vscode.Uri.parse(dotIcon("#30a46c")) }),
    notRun: vscode.window.createTextEditorDecorationType({ gutterIconPath: vscode.Uri.parse(dotIcon("#8b8d98")) }),
    notes: vscode.window.createTextEditorDecorationType({
      after: { margin: "0 0 0 2em", color: new vscode.ThemeColor("editorCodeLens.foreground") },
    }),
    unreached: vscode.window.createTextEditorDecorationType({
      isWholeLine: true,
      borderStyle: "solid",
      borderWidth: "0 0 0 2px",
      borderColor: new vscode.ThemeColor("editorWarning.foreground"),
      overviewRulerColor: new vscode.ThemeColor("editorWarning.foreground"),
    }),
  };
  const lineRange = (line: number) => new vscode.Range(line - 1, 0, line - 1, 0);
  async function paint(editor: vscode.TextEditor): Promise<void> {
    const w = where(editor.document.uri);
    const on = settings().get<boolean>("gutter.enabled", true);
    const found =
      w && on
        ? await ask(async (client) => {
            const ws = await connection.workspace(w.folder.uri.fsPath);
            const path = { ws };
            const [outline, tests, notes, unreached] = await Promise.all([
              client.GET("/api/v1/ws/{ws}/outline", { params: { path, query: { path: w.path } } }),
              client.GET("/api/v1/ws/{ws}/tests/status", { params: { path } }),
              client.GET("/api/v1/ws/{ws}/notes", { params: { path, query: { prefix: w.path, status: "open" } } }),
              client.GET("/api/v1/ws/{ws}/tests/unreached", { params: { path, query: { prefix: w.path } } }),
            ]);
            const open = new Map<string, number>();
            for (const n of notes.data?.items ?? []) {
              if (n.anchor_symbol) open.set(n.anchor_symbol, (open.get(n.anchor_symbol) ?? 0) + 1);
            }
            const missing = unreached.data?.items.find((f) => f.path === w.path)?.missing ?? [];
            return gutterMarks(
              outline.data?.items ?? [],
              (tests.data?.symbols ?? {}) as Record<string, string>,
              open,
              missing,
            );
          })
        : null;
    const m = found ?? { failing: [], passing: [], notRun: [], notes: [], unreached: [] };
    editor.setDecorations(marks.failing, m.failing.map(lineRange));
    editor.setDecorations(marks.passing, m.passing.map(lineRange));
    editor.setDecorations(marks.notRun, m.notRun.map(lineRange));
    editor.setDecorations(marks.unreached, m.unreached.map(lineRange));
    editor.setDecorations(
      marks.notes,
      m.notes.map(([line, n]) => ({
        range: new vscode.Range(line - 1, 0, line - 1, Number.MAX_SAFE_INTEGER),
        renderOptions: { after: { contentText: n === 1 ? "1 note" : `${n} notes` } },
      })),
    );
  }
  function refreshAll(): void {
    details.clear();
    changed.fire();
    const shown = new Set<string>();
    for (const editor of vscode.window.visibleTextEditors) {
      void paint(editor);
      shown.add(editor.document.uri.toString());
      void syncNotes(editor.document.uri);
    }
    // A file still open in a tab that is not in view keeps its threads current too.
    for (const key of threads.keys()) if (!shown.has(key)) void syncNotes(vscode.Uri.parse(key));
  }

  // Notes as comment threads (VSC-05): each note of a file on its block's or symbol's first line, read
  // again when the file is shown, after an index pass or save, and when the server says notes changed.
  type NoteComment = vscode.Comment & { noteId: string; ws: string; saved: string; thread?: vscode.CommentThread };
  function noteOf(thread: vscode.CommentThread): NoteComment | undefined {
    return thread.comments[0] as NoteComment | undefined;
  }
  const notesController = vscode.comments.createCommentController("codeithax-notes", "Code-Ithax notes");
  const threads = new Map<string, vscode.CommentThread[]>();
  async function readOutline(uri: vscode.Uri) {
    const w = where(uri);
    return w
      ? ask(async (client) => {
          const ws = await connection.workspace(w.folder.uri.fsPath);
          const outline = await client.GET("/api/v1/ws/{ws}/outline", {
            params: { path: { ws }, query: { path: w.path } },
          });
          return { ws, path: w.path, symbols: flatten(outline.data?.items ?? []) };
        })
      : null;
  }
  notesController.commentingRangeProvider = {
    provideCommentingRanges: async (document) =>
      ((await readOutline(document.uri))?.symbols ?? []).map(
        (s) => new vscode.Range(s.start_line - 1, 0, s.end_line - 1, 0),
      ),
  };
  async function syncNotes(uri: vscode.Uri): Promise<void> {
    const file = await readOutline(uri);
    const notes =
      file &&
      (await ask(
        async (client) =>
          (
            await client.GET("/api/v1/ws/{ws}/notes", {
              params: { path: { ws: file.ws }, query: { prefix: file.path } },
            })
          ).data?.items,
      ));
    if (!file || !notes) return; // the server is away: the threads shown stay
    // A note being edited keeps its thread, and the text typed so far, until it is saved or cancelled.
    const editing = new Map<string, vscode.CommentThread>();
    const here = new Set(notes.filter((n) => noteLine(n, file.symbols) !== null).map((n) => n.id));
    for (const t of threads.get(uri.toString()) ?? []) {
      const n = noteOf(t);
      if (n && n.mode === vscode.CommentMode.Editing && here.has(n.noteId)) editing.set(n.noteId, t);
      else {
        if (n && n.mode === vscode.CommentMode.Editing)
          void vscode.window.showInformationMessage("Code-Ithax: a note you were editing was deleted or moved.");
        t.dispose();
      }
    }
    const made: vscode.CommentThread[] = [...editing.values()];
    for (const note of notes) {
      if (editing.has(note.id)) continue;
      const line = noteLine(note, file.symbols);
      if (line === null) continue;
      const comment: NoteComment = {
        body: new vscode.MarkdownString(note.body),
        mode: vscode.CommentMode.Preview,
        author: { name: noteAuthor(note) },
        contextValue: "note",
        noteId: note.id,
        ws: file.ws,
        saved: note.body,
      };
      const thread = notesController.createCommentThread(uri, new vscode.Range(line - 1, 0, line - 1, 0), [comment]);
      comment.thread = thread;
      thread.canReply = false;
      thread.label = noteLabel(note) || undefined;
      thread.contextValue = note.status; // open or resolved: picks the Resolve or Reopen button
      thread.state =
        note.status === "resolved" ? vscode.CommentThreadState.Resolved : vscode.CommentThreadState.Unresolved;
      thread.collapsibleState = vscode.CommentThreadCollapsibleState.Collapsed;
      made.push(thread);
    }
    threads.set(uri.toString(), made);
  }
  /** Runs a change to a note, then reads the file's notes, marks and lenses again; true when it was made. */
  async function changeNote(
    uri: vscode.Uri,
    work: (client: Server["client"]) => Promise<unknown>,
    made?: () => void,
  ): Promise<boolean> {
    const done = (await ask(work)) !== null;
    if (done) made?.();
    refreshAll();
    await syncNotes(uri);
    return done;
  }
  const setMode = (comment: NoteComment, mode: vscode.CommentMode) => {
    comment.mode = mode;
    if (comment.thread) comment.thread.comments = [...comment.thread.comments];
  };
  const noteCommands = {
    add: async (reply: vscode.CommentReply) => {
      const line = (reply.thread.range?.start.line ?? 0) + 1;
      const file = await readOutline(reply.thread.uri);
      const symbol = file && symbolAt(file.symbols, line);
      if (!file || !symbol) {
        void vscode.window.showInformationMessage("Code-Ithax: a note goes on an indexed symbol; put it inside one.");
        return;
      }
      const added = await changeNote(reply.thread.uri, (client) =>
        client.POST("/api/v1/ws/{ws}/notes", {
          params: { path: { ws: file.ws } },
          body: { symbol_id: symbol.id, body: reply.text, author: "", tags: [] },
        }),
      );
      if (added) reply.thread.dispose();
      else {
        // VS Code may clear the reply box once the command returns: the text is kept on the clipboard.
        await vscode.env.clipboard.writeText(reply.text);
        void vscode.window.showInformationMessage("Code-Ithax: the note was not added; its text is on the clipboard.");
      }
    },
    edit: (comment: NoteComment) => setMode(comment, vscode.CommentMode.Editing),
    cancel: (comment: NoteComment) => {
      comment.body = new vscode.MarkdownString(comment.saved);
      setMode(comment, vscode.CommentMode.Preview);
    },
    save: async (comment: NoteComment) => {
      const body = typeof comment.body === "string" ? comment.body : comment.body.value;
      const uri = comment.thread?.uri;
      if (!uri) return;
      await changeNote(
        uri,
        (client) =>
          client.PATCH("/api/v1/ws/{ws}/notes/{note_id}", {
            params: { path: { ws: comment.ws, note_id: comment.noteId } },
            body: { body },
          }),
        () => setMode(comment, vscode.CommentMode.Preview), // saved: the read that follows shows the server's
      );
    },
    status: (status: "open" | "resolved") => async (thread: vscode.CommentThread) => {
      const note = noteOf(thread);
      if (!note) return;
      await changeNote(thread.uri, (client) =>
        client.PATCH("/api/v1/ws/{ws}/notes/{note_id}", {
          params: { path: { ws: note.ws, note_id: note.noteId } },
          body: { status },
        }),
      );
    },
    remove: async (thread: vscode.CommentThread) => {
      const note = noteOf(thread);
      const sure = await vscode.window.showWarningMessage("Delete this note?", { modal: true }, "Delete");
      if (!note || sure !== "Delete") return;
      await changeNote(thread.uri, (client) =>
        client.DELETE("/api/v1/ws/{ws}/notes/{note_id}", {
          params: { path: { ws: note.ws, note_id: note.noteId } },
        }),
      );
    },
  };
  // The server's events keep notes, marks and lenses current, once for a burst of events.
  let liveTimer: ReturnType<typeof setTimeout> | undefined;
  const live = listen(
    async () => {
      const server = connection.connected();
      return server ? (await server).openEvents() : null;
    },
    (type) => {
      if (type !== "hello" && type !== "resync" && !LIVE_EVENTS.has(type)) return;
      clearTimeout(liveTimer);
      liveTimer = setTimeout(refreshAll, 300);
    },
  );

  /** The indexed symbol at the cursor: the name there, or else the symbol around it. */
  async function symbolAtCursor(client: Server["client"]) {
    const editor = vscode.window.activeTextEditor;
    const w = editor && where(editor.document.uri);
    if (!editor || !w) return null;
    const ws = await connection.workspace(w.folder.uri.fsPath);
    const at = editor.selection.active;
    const column = Array.from(editor.document.lineAt(at.line).text.slice(0, at.character)).length + 1;
    const def = (
      await client.GET("/api/v1/ws/{ws}/definition", {
        params: { path: { ws }, query: { path: w.path, line: at.line + 1, column } },
      })
    ).data;
    return def?.symbol ? { ws, symbol: def.symbol } : null;
  }

  // The editor panel (VSC-06): ui-core's screens in a webview, fed by message through this connection.
  const panels = new Panels(
    context.extensionUri,
    () => ask(async (_client, server) => server),
    () => connection.reset(),
  );

  /** Opens the panel on the symbol at the cursor: the graph, its history, its changes, its impact, or its
   * Run tab (Run block), which takes the inputs and runs it there (RUN-01). */
  async function openPage(view: Page): Promise<void> {
    // null: the connection failed, and ask() has said so; "none": no indexed symbol at the cursor.
    const found = await ask(async (client) => (await symbolAtCursor(client)) ?? ("none" as const));
    if (found === "none")
      void vscode.window.showInformationMessage("Code-Ithax: put the cursor in an indexed symbol first.");
    else if (found && view === "run" && !runnable(found.symbol))
      void vscode.window.showInformationMessage(
        `Code-Ithax: ${found.symbol.qualname} cannot run as a block. Put the cursor in a function or method.`,
      );
    else if (found) panels.show({ ws: found.ws, to: symbolPage(view, found.symbol.id) });
  }

  /** Opens the panel on a screen of the cursor's workspace folder (or the first folder's). */
  async function openPanel(): Promise<void> {
    const ws = await chosenWorkspace();
    if (!ws) return;
    const found = await ask(symbolAtCursor);
    panels.show({ ws, to: found ? symbolPage("graph", found.symbol.id) : "/explorer?view=split" });
  }

  // While the panel is open, its graph follows the cursor to the symbol there, once the cursor rests.
  let followTimer: ReturnType<typeof setTimeout> | undefined;
  function followCursor(): void {
    if (!panels.open) return;
    clearTimeout(followTimer);
    followTimer = setTimeout(async () => {
      const found = await ask(symbolAtCursor);
      if (found) panels.follow(found.ws, found.symbol.id);
    }, 300);
  }

  /** Runs the tests linked to the symbol at the cursor, then repaints the gutter with their results. */
  async function runTests(): Promise<void> {
    const outcome = await ask(async (client) => {
      const found = await symbolAtCursor(client);
      if (!found) return "Put the cursor in an indexed symbol first.";
      const { ws, symbol } = found;
      const tests = (
        await client.GET("/api/v1/ws/{ws}/tests/for", { params: { path: { ws }, query: { id: symbol.id } } })
      ).data?.items;
      if (!tests?.length) return `No tests are linked to ${symbol.name}.`;
      const started = await client.POST("/api/v1/ws/{ws}/tests/run", {
        params: { path: { ws } },
        body: { test_ids: tests.map((t) => t.id) },
      });
      const job = started.data?.job_id;
      const state = typeof job === "string" ? await connection.waitForJob(client, ws, job) : "failed";
      refreshAll();
      const count = tests.length === 1 ? "1 test" : `${tests.length} tests`;
      if (state === "done") return `Ran ${count} for ${symbol.name}.`;
      return `The run of ${count} for ${symbol.name} ${state === "cancelled" ? "was cancelled" : "failed"}; see Index status or Tests in the browser app.`;
    });
    if (outcome) void vscode.window.showInformationMessage(`Code-Ithax: ${outcome}`);
  }

  // AI on the person's own plan (DOC-07, ADR-97): the server makes the prompt and keeps the answer, and a
  // model of VS Code's writes it. Only these commands start it.
  /** The workspace of the cursor's folder, or of the first folder. */
  async function chosenWorkspace(): Promise<string | null> {
    shownError = ""; // a command run again says its failure again, which ask() would say once
    const editor = vscode.window.activeTextEditor;
    const folder =
      (editor && vscode.workspace.getWorkspaceFolder(editor.document.uri)) ?? vscode.workspace.workspaceFolders?.[0];
    if (!folder) {
      void vscode.window.showInformationMessage("Code-Ithax: open a folder first.");
      return null;
    }
    return ask(() => connection.workspace(folder.uri.fsPath));
  }
  /** ask(), saying also what it keeps quiet about: these are answers to something the person asked for. */
  const askAloud = <T>(work: (client: Server["client"]) => Promise<T>): Promise<T | null> => {
    shownError = ""; // ask() says a failure once; asked for again, it is said again
    return ask(async (client) => {
      try {
        return await work(client);
      } catch (e) {
        if (!(e instanceof ApiError) || ![400, 404, 409].includes(e.problem.status)) throw e;
        void vscode.window.showWarningMessage(`Code-Ithax: ${e.message}`);
        return null;
      }
    });
  };
  const answered = (a: Answer): a is { text: string; model: string } => {
    if ("text" in a) return true;
    if (a.problem) void vscode.window.showWarningMessage(`Code-Ithax: ${a.problem}`);
    return false;
  };

  /** Explains a traced error, or the stack trace on the clipboard, and opens it with the causes. */
  async function explainError(): Promise<void> {
    const ws = await chosenWorkspace();
    if (!ws) return;
    const path = { ws };
    const errors = await ask(
      async (client) =>
        (await client.GET("/api/v1/ws/{ws}/errors", { params: { path, query: { limit: 50 } } })).data?.items ?? [],
    );
    if (!errors) return;
    const picked = await vscode.window.showQuickPick(
      [
        { label: "$(clippy) The stack trace on the clipboard", description: "", id: "" },
        ...errors.map((e) => ({ label: e.error_type ?? "Error", description: e.message ?? "", id: e.id })),
      ],
      { placeHolder: "Which error? It is sent with the code of the likeliest causes, secrets removed." },
    );
    if (!picked) return;
    let id = picked.id;
    if (!id) {
      const trace = await vscode.env.clipboard.readText();
      const traced = await askAloud(
        async (client) =>
          (await client.POST("/api/v1/ws/{ws}/errors", { params: { path }, body: { trace, source: "paste" } })).data,
      );
      if (!traced) return;
      id = traced.id;
    }
    const at = { path: { ws, error_id: id } };
    let suspects: string[] = [];
    const answer = await askModel("Explaining an error", context.globalState, () =>
      askAloud(async (client) => {
        const prompt = (await client.GET("/api/v1/ws/{ws}/errors/{error_id}/prompt", { params: at })).data ?? null;
        suspects = prompt?.suspects ?? [];
        return prompt;
      }),
    );
    if (!answered(answer)) return;
    const saved = await askAloud((client) =>
      client.POST("/api/v1/ws/{ws}/errors/{error_id}/answer", {
        params: at,
        body: { answer: answer.text, model: answer.model, suspects },
      }),
    );
    if (saved) panels.show({ ws, to: `/errors?error=${encodeURIComponent(id)}` });
  }

  /** Writes a README draft for the project or a folder, and opens it for review. */
  async function writeSummary(): Promise<void> {
    const ws = await chosenWorkspace();
    if (!ws) return;
    const folder = await vscode.window.showInputBox({
      prompt: "Which folder? Leave it empty for the whole project.",
      placeHolder: "src/api",
    });
    if (folder === undefined) return;
    let basis: { path: string; source_hash: string; doc_hash: string | null } | undefined;
    const answer = await askModel("Writing a README draft", context.globalState, () =>
      askAloud(async (client) => {
        const query = { path: folder.trim() };
        const p = (await client.GET("/api/v1/ws/{ws}/summaries/prompt", { params: { path: { ws }, query } })).data;
        if (p) basis = { path: p.path, source_hash: p.source_hash, doc_hash: p.doc_hash };
        return p ?? null;
      }),
    );
    if (!answered(answer) || !basis) return;
    const body = { ...basis, answer: answer.text, model: answer.model };
    const draft = await askAloud(
      async (client) =>
        (await client.POST("/api/v1/ws/{ws}/summaries/answer", { params: { path: { ws } }, body })).data,
    );
    if (draft) panels.show({ ws, to: `/summaries?summary=${encodeURIComponent(draft.id)}` });
  }

  // Testing view (VSC-04): the server's discovered tests per workspace folder, run through the server.
  const controller = vscode.tests.createTestController("codeithax", "Code-Ithax");
  const known = new Map<string, { ws: string; test: Test; item: vscode.TestItem }>();
  // A folder's tree as last loaded: kept when the server cannot be reached, dropped with the folder.
  const roots = new Map<string, vscode.TestItem>();
  async function readTests(client: Server["client"], ws: string): Promise<Test[]> {
    const tests: Test[] = [];
    for (let total = 1; tests.length < total; ) {
      const page = (
        await client.GET("/api/v1/ws/{ws}/tests", {
          params: { path: { ws }, query: { limit: 1000, offset: tests.length } },
        })
      ).data;
      if (!page?.items.length) break;
      tests.push(...page.items);
      total = page.total;
    }
    return tests;
  }
  async function loadTests(discover: boolean): Promise<void> {
    const folders = vscode.workspace.workspaceFolders ?? [];
    for (const folder of folders) {
      // Discovery runs project code, so the server refuses it for an untrusted folder: the tests it
      // already knows are listed all the same.
      if (discover)
        await ask(async (client) => {
          const ws = await connection.workspace(folder.uri.fsPath);
          const job = (await client.POST("/api/v1/ws/{ws}/tests/discover", { params: { path: { ws } } })).data?.job_id;
          if (typeof job === "string") await connection.waitForJob(client, ws, job);
        });
      await ask(async (client) => {
        const ws = await connection.workspace(folder.uri.fsPath);
        const tests = await readTests(client, ws);
        for (const id of [...known.keys()]) if (id.startsWith(`${ws}/`)) known.delete(id);
        const files = testsByFile(tests).map(([file, list]) => {
          const uri = file ? vscode.Uri.joinPath(folder.uri, file) : undefined;
          const parent = controller.createTestItem(`${ws}/file:${file}`, file || "(no file)", uri);
          parent.children.replace(
            list.map((test) => {
              const item = controller.createTestItem(`${ws}/${test.id}`, testLabel(test), uri);
              if (test.line) item.range = new vscode.Range(test.line - 1, 0, test.line - 1, 0);
              item.description = testCovers(test);
              known.set(item.id, { ws, test, item });
              return item;
            }),
          );
          return parent;
        });
        // IDs are `<ws>/<test id>`: VS Code refuses a test ID with \0 in it (its own path separator).
        const root = controller.createTestItem(`${ws}/`, folder.name, folder.uri);
        root.children.replace(files);
        roots.set(folder.uri.fsPath, root);
      });
    }
    const open = new Set(folders.map((f) => f.uri.fsPath));
    for (const [path, root] of roots) {
      if (open.has(path)) continue;
      roots.delete(path);
      const ws = root.id.slice(0, -1);
      for (const id of [...known.keys()]) if (id.startsWith(`${ws}/`)) known.delete(id);
    }
    controller.items.replace([...roots.values()]);
  }
  /** Show tested code, from a test's menu in the Testing view: the code the server links the test to
   * (`GET /tests/links`), opened in the editor panel; with more than one, the user picks one. */
  async function showTestedCode(item?: vscode.TestItem): Promise<void> {
    const k = item && known.get(item.id);
    if (!k) {
      void vscode.window.showInformationMessage("Code-Ithax: pick a test, not a file or folder.");
      return;
    }
    const linked = await ask(
      async (client) =>
        (
          await client.GET("/api/v1/ws/{ws}/tests/links", {
            params: { path: { ws: k.ws }, query: { test: k.test.id } },
          })
        ).data?.items ?? [],
    );
    if (!linked) return;
    if (!linked.length) {
      void vscode.window.showInformationMessage(
        `Code-Ithax: no code is linked to ${testLabel(k.test)} yet. Measure its coverage to link it by what it runs.`,
      );
      return;
    }
    const picked =
      linked.length === 1
        ? linked[0]
        : (
            await vscode.window.showQuickPick(
              linked.map((s) => ({
                label: s.qualname,
                description: `${s.path}:${s.start_line}`,
                detail: `${s.link_confidence} confidence, linked by ${s.link_types.join(", ")}`,
                symbol: s,
              })),
              { placeHolder: `Code tested by ${testLabel(k.test)}` },
            )
          )?.symbol;
    if (picked) panels.show({ ws: k.ws, to: symbolPage("graph", picked.id) });
  }

  controller.resolveHandler = async (item) => {
    if (!item) await loadTests(false);
  };
  controller.refreshHandler = () => loadTests(true);
  const leaves = (item: vscode.TestItem): vscode.TestItem[] => {
    const kids: vscode.TestItem[] = [];
    item.children.forEach((c) => {
      kids.push(...leaves(c));
    });
    return known.has(item.id) ? [item] : kids;
  };
  controller.createRunProfile("Run", vscode.TestRunProfileKind.Run, async (request, token) => {
    const chosen: vscode.TestItem[] = [];
    if (request.include) for (const i of request.include) chosen.push(...leaves(i));
    else
      controller.items.forEach((i) => {
        chosen.push(...leaves(i));
      });
    const skip = new Set((request.exclude ?? []).flatMap(leaves).map((i) => i.id));
    const run = controller.createTestRun(request);
    const byWs = new Map<string, string[]>();
    for (const item of chosen.filter((i) => !skip.has(i.id))) {
      const k = known.get(item.id);
      if (!k) continue;
      run.started(item);
      byWs.set(k.ws, [...(byWs.get(k.ws) ?? []), k.test.id]);
    }
    // How each folder's run ended: only a finished job has results of its own to report, and only for
    // tests whose stored run changed (a test the job did not run keeps an older run's result).
    const ended = new Map<string, string>();
    const before = new Map<string, string | null | undefined>();
    for (const [ws, ids] of byWs) {
      if (token.isCancellationRequested) {
        ended.set(ws, "cancelled");
        continue;
      }
      const state = await ask(async (client) => {
        // Each test's last run as the server holds it now: another client may have run it since it was listed.
        for (const t of await readTests(client, ws)) before.set(`${ws}/${t.id}`, t.last_run_at);
        const job = (
          await client.POST("/api/v1/ws/{ws}/tests/run", { params: { path: { ws } }, body: { test_ids: ids } })
        ).data?.job_id;
        if (typeof job !== "string") return "failed";
        const cancel = () =>
          void client.POST("/api/v1/ws/{ws}/jobs/{job_id}/cancel", { params: { path: { ws, job_id: job } } });
        if (token.isCancellationRequested) cancel(); // stopped while the job was being started
        const stop = token.onCancellationRequested(cancel);
        try {
          return await connection.waitForJob(client, ws, job);
        } finally {
          stop.dispose();
        }
      });
      ended.set(ws, state ?? "failed");
    }
    await loadTests(false);
    for (const [ws, ids] of byWs) {
      const state = ended.get(ws);
      for (const id of ids) {
        const k = known.get(`${ws}/${id}`);
        if (!k) continue;
        if (state !== "done") {
          const why = state === "cancelled" ? "The run was cancelled." : "The run failed; see Index status.";
          run.errored(k.item, new vscode.TestMessage(why));
          continue;
        }
        if (k.test.last_run_at === before.get(k.item.id) && !k.test.collect_error) {
          run.errored(k.item, new vscode.TestMessage("The run gave no result."));
          continue;
        }
        const message = new vscode.TestMessage(k.test.collect_error ?? k.test.last_message ?? "");
        const took = k.test.last_duration_ms ?? undefined;
        const result = outcome(k.test);
        if (result === "passed") run.passed(k.item, took);
        else if (result === "failed") run.failed(k.item, message, took);
        else if (result === "skipped") run.skipped(k.item);
        else
          run.errored(k.item, result === "errored" ? message : new vscode.TestMessage("The run gave no result."), took);
      }
    }
    run.end();
    refreshAll(); // lenses and gutter marks show the new results
  });

  // MCP (VSC-09): VS Code's agents reach the server's tools through `codeithax mcp` over stdio, the
  // user's own program, with the editor's environment cut to what the server keeps.
  const mcpChanged = new vscode.EventEmitter<void>();
  const mcp = vscode.lm.registerMcpServerDefinitionProvider("codeithax", {
    onDidChangeMcpServerDefinitions: mcpChanged.event,
    provideMcpServerDefinitions: () => {
      if (!settings().get<boolean>("mcp.enabled", true)) return [];
      const [program = "codeithax", ...first] = settings().inspect<string[]>("server.command")?.globalValue ?? [
        "codeithax",
      ];
      const kept = serverEnv(process.env);
      const env = Object.fromEntries(Object.keys(process.env).map((k) => [k, kept[k] ?? null]));
      const def = new vscode.McpStdioServerDefinition("Code-Ithax", program, [...first, "mcp"], env);
      def.cwd = vscode.Uri.file(homedir()); // never the project's folder (ADR-18), as when starting the server
      return [def];
    },
  });

  context.subscriptions.push(
    controller,
    notesController,
    live,
    { dispose: () => clearTimeout(liveTimer) },
    vscode.commands.registerCommand("codeithax.notes.add", noteCommands.add),
    vscode.commands.registerCommand("codeithax.notes.edit", noteCommands.edit),
    vscode.commands.registerCommand("codeithax.notes.cancel", noteCommands.cancel),
    vscode.commands.registerCommand("codeithax.notes.save", noteCommands.save),
    vscode.commands.registerCommand("codeithax.notes.resolve", noteCommands.status("resolved")),
    vscode.commands.registerCommand("codeithax.notes.reopen", noteCommands.status("open")),
    vscode.commands.registerCommand("codeithax.notes.delete", noteCommands.remove),
    mcp,
    mcpChanged,
    status,
    changed,
    vscode.languages.registerCodeLensProvider(LANGUAGES, lenses),
    vscode.languages.registerHoverProvider(LANGUAGES, hovers),
    vscode.commands.registerCommand("codeithax.reconnect", () => {
      connection.reset();
      shownError = "";
      refreshAll();
    }),
    ...(["graph", "history", "changes", "impact", "run"] as const).map((view) =>
      vscode.commands.registerCommand(`codeithax.show.${view}`, () => openPage(view)),
    ),
    vscode.commands.registerCommand("codeithax.runTests", runTests),
    vscode.commands.registerCommand("codeithax.panel.open", openPanel),
    vscode.commands.registerCommand("codeithax.ai.explainError", explainError),
    vscode.commands.registerCommand("codeithax.ai.writeSummary", writeSummary),
    vscode.commands.registerCommand("codeithax.tests.showCode", showTestedCode),
    vscode.window.onDidChangeTextEditorSelection(followCursor),
    panels,
    { dispose: () => clearTimeout(followTimer) },
    vscode.window.onDidChangeActiveTextEditor((editor) => {
      if (!editor) return;
      void paint(editor);
      void syncNotes(editor.document.uri);
    }),
    vscode.workspace.onDidCloseTextDocument((document) => {
      // A closed file's threads are dropped; opening it again reads its notes afresh.
      for (const t of threads.get(document.uri.toString()) ?? []) t.dispose();
      threads.delete(document.uri.toString());
    }),
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration("codeithax.gutter") || e.affectsConfiguration("codeithax.codeLens")) refreshAll();
      if (e.affectsConfiguration("codeithax.mcp") || e.affectsConfiguration("codeithax.server")) mcpChanged.fire();
    }),
    ...Object.values(marks),
    // The server re-indexes a saved file within a second (IDX-06); ask for fresh lenses after that,
    // once for a burst of saves.
    vscode.workspace.onDidSaveTextDocument(() => {
      clearTimeout(refresh);
      refresh = setTimeout(refreshAll, 1500);
    }),
    { dispose: () => clearTimeout(refresh) },
  );
  for (const editor of vscode.window.visibleTextEditors) {
    void paint(editor);
    void syncNotes(editor.document.uri);
  }
}

export function deactivate(): void {}
