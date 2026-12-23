import { mkdir, mkdtemp, writeFile } from "node:fs/promises";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { proofFor } from "./connection.ts";
import { activate } from "./extension.ts";
import {
  type CodeLens,
  EventEmitter,
  FakeEditor,
  FakeModel,
  type FakePanel,
  FakeThread,
  fake,
  type Hover,
  LanguageModelError,
  MarkdownString,
  Position,
  Range,
  Uri,
} from "./testing/vscode.ts";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const sym = (id: string, kind: string, line: number, children: unknown[] = []) => ({
  id,
  kind,
  name: id,
  qualname: `pkg.m.${id}`,
  path: "pkg/m.py",
  lang: "py",
  start_line: line,
  end_line: line + 2,
  signature: null,
  docstring: null,
  parent_id: null,
  is_test: false,
  children,
});
const edge = (other: string, path: string, line: number) => ({
  other_id: other,
  other_name: other,
  other_path: path,
  other_kind: "function",
  other_parent: null,
  kind: "calls",
  confidence: "high",
  resolver: "import",
  line,
  args: null,
  disputed: false,
});

const note = (id: string, symbol: string, status: string, extra: Record<string, unknown> = {}) => ({
  id,
  body: `note ${id}`,
  tags: [],
  status,
  visibility: "private",
  author: null,
  author_kind: "human",
  created_at: "",
  updated_at: "",
  anchor_symbol: symbol,
  anchor_state: "attached",
  block_lines: null,
  block_path: null,
  ...extra,
});
let notes = [note("n1", "area", "open", { tags: ["units"] })];
let noteCalls: [string, string, unknown][] = [];
let refuseNotes = false;

/** A server whose workspace holds pkg/m.py: module m, function f (called from pkg/a.py:9), class C.area. */
function server(url: URL, request: Request): Response | Promise<Response> {
  const q = url.searchParams;
  // A second folder, /proj2, is workspace w2: the same tests, with the opposite results.
  const second = /^\/api\/v1\/ws\/w2\/(tests|jobs|index)/.test(url.pathname);
  const path = second ? url.pathname.replace("/api/v1/ws/w2/", "/api/v1/ws/w1/") : url.pathname;
  if (path === "/api/v1/ws/w1/jobs/j2/cancel") {
    cancelled.push(second ? "w2:j2" : "w1:j2");
    return json({ state: "cancelled" });
  }
  switch (path) {
    case "/api/v1/hello":
      return json({ version: "0.9", api_version: "1.0" });
    case "/api/v1/ws":
      if (request.method === "GET") return json([{ id: firstWs, name: firstWs === "w1" ? "proj" : "other" }]);
      if (refuseOpen)
        return json({ status: 409, code: "conflict", detail: "another Code-Ithax server owns this workspace" }, 409);
      return request.json().then((body) => {
        const root = (body as { root: string }).root;
        const id = root === "/proj2" ? "w2" : "w1";
        return json({ id, name: id, root, trusted: false, watch: "on", counts: {} });
      });
    case "/api/v1/ws/w1/index":
      indexed++;
      return json({ job_id: "j1" });
    case "/api/v1/ws/w1/jobs/j1":
      return json({ state: "done" });
    case "/api/v1/ws/w1/outline":
      if (q.get("path") !== "pkg/m.py") return json({ status: 404, code: "not_found" }, 404);
      return json({
        path: "pkg/m.py",
        items: [sym("m", "module", 1, [sym("f", "function", 3), sym("C", "class", 8, [sym("area", "method", 9)])])],
      });
    case "/api/v1/ws/w1/notes": {
      if (request.method === "POST" && refuseNotes)
        return json({ status: 404, code: "not_found", detail: "no such symbol" }, 404);
      if (request.method === "POST")
        return request.json().then((body) => {
          noteCalls.push(["POST", "", body]);
          return json(note("n9", "f", "open"));
        });
      expect(q.get("prefix")).toBe("pkg/m.py");
      const status = q.get("status");
      return json({ total: notes.length, items: notes.filter((n) => !status || n.status === status) });
    }
    case "/api/v1/ws/w1/notes/n1":
      if (request.method === "DELETE") {
        noteCalls.push(["DELETE", "n1", null]);
        return new Response(null, { status: 204 });
      }
      return request.json().then((body) => {
        noteCalls.push(["PATCH", "n1", body]);
        return json(note("n1", "area", "open"));
      });
    case "/api/v1/ws/w1/symbol": {
      const id = q.get("id") ?? "";
      const callers = id === "f" ? [edge("g", "pkg/a.py", 9)] : [];
      return json({ ...sym(id, id === "C" ? "class" : "function", 3), callers, callees: [], children: [] });
    }
    case "/api/v1/ws/w1/tests/for":
      return json({
        items: q.get("id") === "f" ? [{ id: "tests/test_m.py::test_f", file: "tests/test_m.py", line: 2 }] : [],
      });
    case "/api/v1/ws/w1/tests": {
      const t = (id: string, line: number, last: string | null, message: string | null = null) => ({
        id,
        framework: "pytest",
        file: "tests/test_m.py",
        line,
        state: "runnable",
        last_status: ran.length ? last : null,
        last_message: ran.length ? message : null,
        last_run_at: ran.includes(id) ? `2026-12-12T09:00:0${ran.length}Z` : staleRunAt,
        last_duration_ms: ran.length ? 12 : null,
        collect_error: null,
        params: {},
        symbol_id: null,
        covers: id.endsWith("test_f")
          ? {
              count: 3,
              first: [
                { id: "f", name: "f" },
                { id: "g", name: "g" },
              ],
            }
          : { count: 0, first: [] },
      });
      const all = second
        ? [t("tests/test_m.py::test_f", 2, "failed", "assert 3 == 4"), t("tests/test_m.py::test_g", 6, "passed")]
        : [t("tests/test_m.py::test_f", 2, "passed"), t("tests/test_m.py::test_g", 6, "failed", "assert 1 == 2")];
      const offset = Number(q.get("offset") ?? 0);
      return json({ total: all.length, offset, items: all.slice(offset, offset + 1) }); // one per page
    }
    case "/api/v1/ws/w1/tests/links": {
      const linked = (id: string, line: number, confidence: string) => ({
        ...sym(id, "function", line),
        link_confidence: confidence,
        link_types: ["static"],
      });
      const test = q.get("test");
      if (test === "tests/test_m.py::test_f")
        return json({ test_id: test, items: [linked("f", 3, "high"), linked("g", 9, "low")] });
      if (test === "tests/test_m.py::test_g") return json({ test_id: test, items: [] });
      return json({ test_id: test, items: [linked("h", 12, "medium")] });
    }
    case "/api/v1/ws/w1/tests/discover":
      if (untrusted)
        return json({ status: 403, code: "untrusted_workspace", detail: "trust this folder to run its code" }, 403);
      discovered++;
      return json({ job_id: "j2" });
    case "/api/v1/ws/w1/tests/status":
      return json({ symbols: { f: "failing", area: "passing" } });
    case "/api/v1/ws/w1/tests/unreached":
      return json({ items: [{ path: q.get("prefix"), missing: [4, 5] }] });
    case "/api/v1/ws/w1/tests/run":
      return request.json().then((body) => {
        ran.push(...(body as { test_ids: string[] }).test_ids.filter((id) => !deselected.includes(id)));
        ranIn.push(second ? "w2" : "w1");
        return json({ job_id: "j2" });
      });
    case "/api/v1/ws/w1/jobs/j2":
      onJobPoll?.();
      return json({ state: runState });
    case "/api/v1/ws/w1/errors":
      if (request.method === "GET")
        return json({ total: 1, items: [{ id: "e1", error_type: "KeyError", message: "'x'" }] });
      return request.json().then((body) => {
        posted.push(["trace", body]);
        if ((body as { trace: string }).trace === "hello")
          return json({ status: 400, code: "bad_request", detail: "no traceback in the text" }, 400);
        return json({ id: "e2" }, 201);
      });
    case "/api/v1/ws/w1/errors/e1/prompt":
    case "/api/v1/ws/w1/errors/e2/prompt":
      if (untrusted) return json({ status: 403, code: "untrusted_workspace", detail: "trust this folder first" }, 403);
      return json({ system: "Explain.", user: path, suspects: ["py:a:f"] });
    case "/api/v1/ws/w1/errors/e1/answer":
    case "/api/v1/ws/w1/errors/e2/answer":
      return request.json().then((body) => {
        posted.push([path, body]);
        return json({ batch: "b1", hypotheses: 1 });
      });
    case "/api/v1/ws/w1/summaries/prompt":
      return json({ system: "Write.", user: "facts", path: q.get("path"), source_hash: "s1", doc_hash: null });
    case "/api/v1/ws/w1/summaries/answer":
      return request.json().then((body) => {
        posted.push([path, body]);
        return json({ id: "sum1" });
      });
    case "/api/v1/ws/w1/definition":
      expect([q.get("path"), q.get("line"), q.get("column")]).toEqual(["pkg/a.py", "9", "6"]);
      return json({
        path: "pkg/a.py",
        line: 9,
        column: 6,
        name: "f",
        match: "reference",
        symbol: sym("f", defKind, 3),
        confidence: "high",
        how: "import",
      });
  }
  void request;
  return json({ status: 404 }, 404);
}

let runtime: string;
let posted: [string, unknown][] = [];
let refuseOpen = false;
let ran: string[] = [];
let firstWs = "w1";
let discovered = 0;
let runState = "done";
let indexed = 0;
let token = "tok";
let cancelled: string[] = [];
let ranIn: string[] = [];
let untrusted = false;
let staleRunAt: string | null = null;
let deselected: string[] = [];
let onJobPoll: (() => void) | null = null;
let defKind = "function";
beforeEach(async () => {
  defKind = "function";
  cancelled = [];
  ranIn = [];
  untrusted = false;
  notes = [note("n1", "area", "open", { tags: ["units"] })];
  noteCalls = [];
  posted = [];
  refuseNotes = false;
  staleRunAt = null;
  deselected = [];
  onJobPoll = null;
  refuseOpen = false;
  ran = [];
  firstWs = "w1";
  discovered = 0;
  runState = "done";
  indexed = 0;
  token = "tok";
  fake.reset();
  fake.folders = [{ uri: Uri.file("/proj"), name: "proj", index: 0 }];
  runtime = await mkdtemp(join(tmpdir(), "cix-"));
  vi.stubEnv("XDG_RUNTIME_DIR", runtime);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request) => {
      const url = new URL(input.url);
      if (url.port !== "5123") throw new TypeError("fetch failed");
      if (url.pathname === "/api/v1/prove")
        return json({ proof: proofFor(token, url.searchParams.get("challenge") ?? "") });
      if (input.headers.get("Authorization") !== `Bearer ${token}`) return json({ status: 401 }, 401);
      return server(url, input);
    }),
  );
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

const serverRuns = async (tok = "tok") => {
  await mkdir(join(runtime, "codeithax"), { recursive: true });
  await writeFile(
    join(runtime, "codeithax", "server.json"),
    JSON.stringify({ pid: 1, port: 5123, token: tok, version: "0.9" }),
  );
};
const live = () => fake.notes?.threads.filter((t) => !t.disposed) ?? [];
const doc = (path: string, line = "") => ({ uri: Uri.file(path), lineAt: () => ({ text: line }) });

describe("the extension", () => {
  it("draws callers, callees, tests and open notes over functions and methods", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    const lenses = (await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"))) as CodeLens[];
    expect(lenses.map((l) => l.range.start.line)).toEqual([2, 2, 2, 7, 7, 7, 8, 8, 8, 8]);
    const resolved = (await Promise.all(lenses.map((l) => fake.lensProvider?.resolveCodeLens?.(l)))) as CodeLens[];
    expect(resolved.map((l) => l.command?.title)).toEqual([
      "1 caller",
      "0 callees",
      "1 test, not run",
      ...["0 callers", "0 callees", "no tests"],
      ...["0 callers", "0 callees", "no tests", "1 note"],
    ]);
    const callers = resolved[0]?.command;
    expect(callers?.command).toBe("editor.action.showReferences");
    const [, , places] = (callers?.arguments ?? []) as [unknown, unknown, { uri: Uri; range: { line: number } }[]];
    expect(places.map((p) => [p.uri.fsPath, p.range.line])).toEqual([["/proj/pkg/a.py", 8]]);
    expect(resolved[1]?.command?.command).toBe(""); // nothing to go to
    expect(fake.status.text).toBe("$(type-hierarchy) Code-Ithax");
  });

  it("indexes each folder it opens and asks for lenses again when the pass ends", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"));
    await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"));
    expect(indexed).toBe(1);
    await vi.waitFor(() => expect(EventEmitter.all[0]?.fired).toBe(1));
  });

  it("shows a refused folder once, and finds a server with a new token again", async () => {
    await serverRuns();
    refuseOpen = true;
    activate({ subscriptions: [] } as never);
    expect(await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"))).toEqual([]);
    expect(fake.warnings).toEqual(["another Code-Ithax server owns this workspace"]);
    expect(fake.status.text).toBe("$(warning) Code-Ithax");
    refuseOpen = false;
    expect(await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"))).toHaveLength(10);
    token = "new"; // the server restarted with a new token: the old one is refused
    await serverRuns("new");
    expect(await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"))).toEqual([]);
    expect(await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"))).toHaveLength(10);
  });

  it("keeps symbol details apart per workspace folder", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    const lenses = (await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"))) as (CodeLens & {
      ws: string;
    })[];
    const first = lenses[0] as CodeLens & { ws: string };
    await fake.lensProvider?.resolveCodeLens?.(first);
    const other = Object.assign(Object.create(Object.getPrototypeOf(first)), first, { ws: "w2", command: undefined });
    await fake.lensProvider?.resolveCodeLens?.(other);
    expect(other.command?.title).toBe(""); // w2 has no such symbol: not w1's "1 caller"
  });

  it("shows nothing for files outside the folders or not indexed", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    expect(await fake.lensProvider?.provideCodeLenses?.(doc("/elsewhere/x.py"))).toEqual([]);
    expect(await fake.lensProvider?.provideCodeLenses?.(doc("/proj/new.py"))).toEqual([]);
    expect(fake.warnings).toEqual([]);
  });

  it("hovers over a use with how it was resolved, counting columns in characters", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    // "😀 = f()": the emoji is two UTF-16 units, one character, so f's column is 6.
    const hover = (await fake.hoverProvider?.provideHover?.(doc("/proj/pkg/a.py", "😀 = f()"), {
      line: 8,
      character: 6,
    })) as Hover;
    expect(hover.contents.value).toBe(
      "**Code-Ithax** function `pkg.m.f`\n\nResolved by import, high confidence.\n\n1 caller, 0 callees, 1 test, not run.",
    );
  });

  it("starts only the program named in the user's own settings, and says what failed", async () => {
    fake.settings["server.command"] = ["folder-chosen-program"]; // a folder's settings: ignored
    fake.userSettings["server.command"] = ["/nonexistent/codeithax"];
    activate({ subscriptions: [] } as never);
    expect(await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"))).toEqual([]);
    expect(fake.warnings).toHaveLength(1);
    expect(fake.warnings[0]).toMatch(/^Could not start the Code-Ithax server with \/nonexistent\/codeithax/);
    expect(fake.status.text).toBe("$(warning) Code-Ithax");
    await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"));
    expect(fake.warnings).toHaveLength(1); // the same failure is shown once
    await serverRuns();
    fake.commands.get("codeithax.reconnect")?.();
    expect(await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"))).toHaveLength(10);
  });

  it("draws no lenses when they are turned off", async () => {
    await serverRuns();
    fake.settings["codeLens.enabled"] = false;
    activate({ subscriptions: [] } as never);
    expect(await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"))).toEqual([]);
  });

  it("asks for lenses again once after a burst of saves", async () => {
    vi.useFakeTimers();
    try {
      activate({ subscriptions: [] } as never);
      const changed = EventEmitter.all[0];
      fake.save?.();
      vi.advanceTimersByTime(1000);
      fake.save?.();
      vi.advanceTimersByTime(1499);
      expect(changed?.fired).toBe(0);
      vi.advanceTimersByTime(1);
      expect(changed?.fired).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("marks test status, open notes and unreached lines in the gutter", async () => {
    await serverRuns();
    const editor = new FakeEditor(doc("/proj/pkg/m.py"), { active: new Position(0, 0) });
    fake.editors = [editor];
    activate({ subscriptions: [] } as never);
    await vi.waitFor(() => expect(editor.marks.get("unreached")).toHaveLength(2));
    const lines = (name: string) => (editor.marks.get(name) as { start: Position }[]).map((r) => r.start.line);
    expect([lines("failing"), lines("passing"), lines("notRun"), lines("unreached")]).toEqual([[2], [8], [], [3, 4]]);
    const notes = editor.marks.get("notes") as {
      range: { start: Position };
      renderOptions: { after: { contentText: string } };
    }[];
    expect(notes.map((n) => [n.range.start.line, n.renderOptions.after.contentText])).toEqual([[8, "1 note"]]);
  });

  it("clears the gutter as soon as it is turned off", async () => {
    await serverRuns();
    const editor = new FakeEditor(doc("/proj/pkg/m.py"), { active: new Position(0, 0) });
    fake.editors = [editor];
    activate({ subscriptions: [] } as never);
    await vi.waitFor(() => expect(editor.marks.get("failing")).toHaveLength(1));
    fake.settings["gutter.enabled"] = false;
    fake.configChanged?.("codeithax.gutter.enabled");
    await vi.waitFor(() => expect(editor.marks.get("failing")).toEqual([]));
  });

  it("opens the symbol at the cursor in the editor panel, which asks the server only through the extension", async () => {
    await serverRuns();
    fake.active = new FakeEditor(doc("/proj/pkg/a.py", "😀 = f()"), { active: new Position(8, 6) });
    activate({ subscriptions: [], extensionUri: Uri.file("/ext") } as never);
    await fake.commands.get("codeithax.show.graph")?.();
    expect(fake.opened).toEqual([]); // no browser
    const panel = fake.panels[0] as FakePanel;
    expect(panel.viewType).toBe("codeithax.panel");
    expect(panel.options.localResourceRoots).toEqual([Uri.file("/ext/dist")]);
    expect(panel.webview.html).toContain('data-ws="w1" data-to="/explorer?symbol=f&amp;view=split"');
    expect(panel.webview.html).toContain("connect-src 'none'");
    expect(panel.webview.html).toContain('src="file:/ext/dist/webview.js"');
    // The page asks the API by message; the extension adds the token, and anything but the API is refused.
    panel.post({ kind: "ready" });
    panel.post({ kind: "fetch", id: 1, method: "GET", path: "/api/v1/ws" });
    panel.post({ kind: "fetch", id: 2, method: "GET", path: "/launch?token=x" });
    await vi.waitFor(() => expect(panel.posted).toHaveLength(2));
    const answers = panel.posted as { id: number; status: number; body: string }[];
    const byId = (id: number) => answers.find((a) => a.id === id);
    expect([byId(1)?.status, JSON.parse(byId(1)?.body ?? "null")[0].id]).toEqual([200, "w1"]);
    expect(byId(2)?.status).toBe(400);
    // Another command moves the open panel instead of opening a second one.
    await fake.commands.get("codeithax.show.history")?.();
    expect(fake.panels).toHaveLength(1);
    expect(panel.revealed).toBe(1);
    expect(panel.posted.at(-1)).toEqual({ kind: "show", ws: "w1", to: "/explorer?symbol=f&tab=history" });
    // Run block opens the symbol's Run tab, where it takes the inputs; a class cannot run, and says so.
    await fake.commands.get("codeithax.show.run")?.();
    expect(panel.posted.at(-1)).toEqual({ kind: "show", ws: "w1", to: "/explorer?symbol=f&tab=run" });
    defKind = "class";
    await fake.commands.get("codeithax.show.run")?.();
    expect(panel.posted.at(-1)).toEqual({ kind: "show", ws: "w1", to: "/explorer?symbol=f&tab=run" });
    fake.active = undefined;
    await fake.commands.get("codeithax.show.impact")?.();
    expect(fake.infos).toEqual([
      "Code-Ithax: pkg.m.f cannot run as a block. Put the cursor in a function or method.",
      "Code-Ithax: put the cursor in an indexed symbol first.",
    ]);
  });

  it("opens the panel on the folder's graph and code view when no editor is open", async () => {
    await serverRuns();
    fake.active = undefined;
    activate({ subscriptions: [], extensionUri: Uri.file("/ext") } as never);
    await fake.commands.get("codeithax.panel.open")?.();
    expect((fake.panels[0] as FakePanel).webview.html).toContain('data-ws="w1" data-to="/explorer?view=split"');
  });

  it("moves the panel's graph with the cursor once it rests, and only while a panel is open", async () => {
    await serverRuns();
    fake.active = new FakeEditor(doc("/proj/pkg/a.py", "😀 = f()"), { active: new Position(8, 6) });
    activate({ subscriptions: [], extensionUri: Uri.file("/ext") } as never);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      fake.selected?.(); // no panel yet: nothing asked
      await vi.advanceTimersByTimeAsync(400);
      expect(fake.panels).toEqual([]);
      await fake.commands.get("codeithax.panel.open")?.();
      const panel = fake.panels[0] as FakePanel;
      panel.post({ kind: "ready" });
      fake.selected?.();
      fake.selected?.(); // a burst of moves asks once
      await vi.advanceTimersByTimeAsync(400);
      await vi.waitFor(() => expect(panel.posted).toEqual([{ kind: "follow", ws: "w1", symbol: "f" }]));
      panel.dispose();
      fake.selected?.();
      await vi.advanceTimersByTimeAsync(400);
      expect(panel.posted).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("relays the panel's event socket to the server's, both ways", async () => {
    const sockets: { url: string; sent: string[]; closed: boolean; s: Record<string, unknown> }[] = [];
    vi.stubGlobal(
      "WebSocket",
      class {
        sent: string[] = [];
        closed = false;
        onopen: (() => void) | null = null;
        onmessage: ((m: { data: string }) => void) | null = null;
        onclose: (() => void) | null = null;
        constructor(url: string) {
          sockets.push({ url, sent: this.sent, closed: false, s: this as unknown as Record<string, unknown> });
        }
        send(data: string) {
          this.sent.push(data);
        }
        close() {
          (sockets.find((x) => x.s === (this as unknown)) as { closed: boolean }).closed = true;
        }
      },
    );
    await serverRuns();
    fake.active = new FakeEditor(doc("/proj/pkg/a.py", "😀 = f()"), { active: new Position(8, 6) });
    activate({ subscriptions: [], extensionUri: Uri.file("/ext") } as never);
    await fake.commands.get("codeithax.panel.open")?.();
    const panel = fake.panels[0] as FakePanel;
    panel.post({ kind: "ready" });
    panel.post({ kind: "socket.open", id: 7 });
    await vi.waitFor(() => expect(sockets.map((s) => s.url)).toContain("ws://127.0.0.1:5123/api/v1/events"));
    const relay = sockets.at(-1) as (typeof sockets)[number];
    const server = relay.s as { onopen: () => void; onmessage: (m: { data: string }) => void; onclose: () => void };
    server.onopen();
    panel.post({ kind: "socket.send", id: 7, data: '{"type":"hello"}' });
    server.onmessage({ data: '{"type":"job.done","seq":3}' });
    expect(relay.sent).toEqual(['{"type":"hello"}']);
    expect(panel.posted.filter((m) => (m as { id?: number }).id === 7)).toEqual([
      { kind: "socket.open", id: 7 },
      { kind: "socket.message", id: 7, data: '{"type":"job.done","seq":3}' },
    ]);
    // Closing the panel closes its server sockets.
    panel.dispose();
    expect(relay.closed).toBe(true);
  });

  it("says when a test run failed", async () => {
    await serverRuns();
    runState = "failed";
    fake.active = new FakeEditor(doc("/proj/pkg/a.py", "😀 = f()"), { active: new Position(8, 6) });
    activate({ subscriptions: [] } as never);
    await fake.commands.get("codeithax.runTests")?.();
    expect(fake.infos[0]).toMatch(/^Code-Ithax: The run of 1 test for f failed;/);
  });

  it("runs the tests linked to the symbol at the cursor and waits for them", async () => {
    await serverRuns();
    fake.active = new FakeEditor(doc("/proj/pkg/a.py", "😀 = f()"), { active: new Position(8, 6) });
    activate({ subscriptions: [] } as never);
    await fake.commands.get("codeithax.runTests")?.();
    expect(ran).toEqual(["tests/test_m.py::test_f"]);
    expect(fake.infos).toEqual(["Code-Ithax: Ran 1 test for f."]);
  });

  it("lists the server's tests per folder and file in the Testing view", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    const root = c?.items.map.get("w1/");
    const file = root?.children.map.get("w1/file:tests/test_m.py");
    expect([root?.label, file?.label, file?.uri?.fsPath]).toEqual(["proj", "tests/test_m.py", "/proj/tests/test_m.py"]);
    expect([...(file?.children.map.values() ?? [])].map((i) => [i.label, i.range?.start.line])).toEqual([
      ["test_f", 1],
      ["test_g", 5],
    ]);
    expect(discovered).toBe(0); // listing never runs project code; Refresh discovers
    await c?.refreshHandler?.();
    expect(discovered).toBe(1);
  });

  it("describes each test by the code it is linked to and opens that code from the test's menu", async () => {
    await serverRuns();
    activate({ subscriptions: [], extensionUri: Uri.file("/ext") } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    const file = c?.items.map.get("w1/")?.children.map.get("w1/file:tests/test_m.py");
    const [f, g] = [...(file?.children.map.values() ?? [])];
    expect([f?.description, g?.description]).toEqual(["tests f, g +1 more", undefined]);
    const show = fake.commands.get("codeithax.tests.showCode") as unknown as (item?: unknown) => Promise<void>;
    // Two linked symbols: the user picks one, which opens in the editor panel.
    fake.pickAt = 1;
    await show(f);
    expect(fake.quickPicks).toEqual([{ labels: ["pkg.m.f", "pkg.m.g"], placeHolder: "Code tested by test_f" }]);
    const panel = fake.panels[0] as FakePanel;
    expect(panel.webview.html).toContain('data-ws="w1" data-to="/explorer?symbol=g&amp;view=split"');
    // Dismissing the pick opens nothing; a test with no link, or a file, says why.
    fake.pickAt = undefined;
    panel.post({ kind: "ready" });
    await show(f);
    expect(panel.posted).toEqual([]);
    await show(g);
    await show(file);
    expect(fake.infos).toEqual([
      "Code-Ithax: no code is linked to test_g yet. Measure its coverage to link it by what it runs.",
      "Code-Ithax: pick a test, not a file or folder.",
    ]);
  });

  it("runs the chosen tests through the server and reports each result", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    const file = c?.items.map.get("w1/")?.children.map.get("w1/file:tests/test_m.py");
    const lensesAsked = EventEmitter.all[0]?.fired ?? 0;
    await c?.runHandler?.({ include: file ? [file] : [] }, { onCancellationRequested: () => ({ dispose() {} }) });
    expect(ran).toEqual(["tests/test_m.py::test_f", "tests/test_m.py::test_g"]);
    expect(EventEmitter.all[0]?.fired).toBe(lensesAsked + 1); // lenses asked for again with the results
    expect(c?.reported).toEqual([
      ["started", "w1/tests/test_m.py::test_f"],
      ["started", "w1/tests/test_m.py::test_g"],
      ["passed", "w1/tests/test_m.py::test_f"],
      ["failed", "w1/tests/test_m.py::test_g", "assert 1 == 2"],
      ["end", ""],
    ]);
  });

  it("reports each folder's results on that folder's tests when two folders share test IDs", async () => {
    await serverRuns();
    fake.folders.push({ uri: Uri.file("/proj2"), name: "proj2", index: 1 });
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    const files = ["w1", "w2"].map((ws) => c?.items.map.get(`${ws}/`)?.children.map.get(`${ws}/file:tests/test_m.py`));
    await c?.runHandler?.(
      { include: files.flatMap((f) => (f ? [f] : [])) },
      { onCancellationRequested: () => ({ dispose() {} }) },
    );
    expect(c?.reported.filter(([what]) => what !== "started")).toEqual([
      ["passed", "w1/tests/test_m.py::test_f"],
      ["failed", "w1/tests/test_m.py::test_g", "assert 1 == 2"],
      ["failed", "w2/tests/test_m.py::test_f", "assert 3 == 4"],
      ["passed", "w2/tests/test_m.py::test_g"],
      ["end", ""],
    ]);
  });

  it("cancels the server's job when the run is stopped, and reports no stale results", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    const file = c?.items.map.get("w1/")?.children.map.get("w1/file:tests/test_m.py");
    let stop: (() => void) | null = null;
    let disposed = 0;
    const token = {
      onCancellationRequested: (f: () => void) => {
        stop = f;
        return { dispose: () => disposed++ };
      },
    };
    onJobPoll = () => {
      stop?.(); // the user stops the run while the job runs
      runState = "cancelled";
    };
    await c?.runHandler?.({ include: file ? [file] : [] }, token);
    expect([cancelled, disposed]).toEqual([["w1:j2"], 1]);
    expect(c?.reported.filter(([what]) => what !== "started")).toEqual([
      ["errored", "w1/tests/test_m.py::test_f", "The run was cancelled."],
      ["errored", "w1/tests/test_m.py::test_g", "The run was cancelled."],
      ["end", ""],
    ]);
  });

  it("drops a removed folder's tests from the Testing view", async () => {
    await serverRuns();
    fake.folders.push({ uri: Uri.file("/proj2"), name: "proj2", index: 1 });
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    expect([...(c?.items.map.keys() ?? [])]).toEqual(["w1/", "w2/"]);
    fake.folders.pop();
    await c?.resolveHandler?.();
    expect([...(c?.items.map.keys() ?? [])]).toEqual(["w1/"]);
  });

  it("shows each note of a file as a comment thread on its block's or symbol's first line", async () => {
    await serverRuns();
    notes.push(
      note("n2", "f", "resolved", {
        author: "helper",
        author_kind: "agent",
        block_lines: [4, 5],
        anchor_state: "moved",
      }),
      note("n3", "pkg/other.py::x", "open"), // another file's symbol: shown there, not here
    );
    fake.editors = [new FakeEditor(doc("/proj/pkg/m.py"), { active: new Position(0, 0) })];
    activate({ subscriptions: [] } as never);
    await vi.waitFor(() => expect(live()).toHaveLength(2));
    const shown = live().map((t) => [
      t.uri.fsPath,
      t.range.start.line,
      (t.comments[0]?.body as MarkdownString | undefined)?.value,
      t.comments[0]?.author.name,
      t.label,
      t.state,
      t.contextValue,
      t.canReply,
    ]);
    expect(shown).toEqual([
      ["/proj/pkg/m.py", 8, "note n1", "you", "#units", 0, "open", false],
      ["/proj/pkg/m.py", 3, "note n2", "helper (agent)", "(moved)", 1, "resolved", false],
    ]);
    // Each symbol's lines take a new note.
    const ranges = await fake.notes?.commentingRangeProvider?.provideCommentingRanges(doc("/proj/pkg/m.py"));
    expect(ranges?.map((r) => [r.start.line, r.end.line])).toEqual([
      [0, 2],
      [2, 4],
      [7, 9],
      [8, 10],
    ]);
  });

  it("adds, edits, resolves and deletes notes through the server", async () => {
    await serverRuns();
    fake.editors = [new FakeEditor(doc("/proj/pkg/m.py"), { active: new Position(0, 0) })];
    activate({ subscriptions: [] } as never);
    await vi.waitFor(() => expect(live()).toHaveLength(1));
    const run = (name: string, arg: unknown) => (fake.commands.get(name) as unknown as (a: unknown) => unknown)(arg);
    // A new thread on line 4 (inside f) becomes a note on f; one outside every symbol is refused.
    const draft = new FakeThread(Uri.file("/proj/pkg/m.py"), new Range(3, 0, 3, 0), []);
    await run("codeithax.notes.add", { thread: draft, text: "why?" });
    expect(draft.disposed).toBe(true);
    await run("codeithax.notes.add", {
      thread: new FakeThread(Uri.file("/proj/pkg/m.py"), new Range(40, 0, 40, 0), []),
      text: "x",
    });
    expect(fake.infos).toEqual(["Code-Ithax: a note goes on an indexed symbol; put it inside one."]);
    const thread = live()[0] as FakeThread;
    const comment = thread.comments[0] as FakeThread["comments"][number];
    run("codeithax.notes.edit", comment);
    expect(comment.mode).toBe(0); // editing
    comment.body = "changed, then cancelled";
    run("codeithax.notes.cancel", comment);
    expect([comment.mode, (comment.body as unknown as MarkdownString).value]).toEqual([1, "note n1"]);
    comment.body = new MarkdownString("better words");
    await run("codeithax.notes.save", comment);
    await run("codeithax.notes.resolve", thread);
    await run("codeithax.notes.reopen", thread);
    await run("codeithax.notes.delete", thread); // the confirmation is dismissed: nothing is deleted
    fake.answer = "Delete";
    await run("codeithax.notes.delete", thread);
    expect(noteCalls).toEqual([
      ["POST", "", { symbol_id: "f", body: "why?", author: "", tags: [] }],
      ["PATCH", "n1", { body: "better words" }],
      ["PATCH", "n1", { status: "resolved" }],
      ["PATCH", "n1", { status: "open" }],
      ["DELETE", "n1", null],
    ]);
    // Each change reads the file's notes again: the old threads go, new ones come.
    expect(thread.disposed).toBe(true);
  });

  it("keeps a note being edited, and a refused new note's draft, when notes are read again", async () => {
    await serverRuns();
    fake.editors = [new FakeEditor(doc("/proj/pkg/m.py"), { active: new Position(0, 0) })];
    activate({ subscriptions: [] } as never);
    await vi.waitFor(() => expect(live()).toHaveLength(1));
    const run = (name: string, arg: unknown) => (fake.commands.get(name) as unknown as (a: unknown) => unknown)(arg);
    const thread = live()[0] as FakeThread;
    const comment = thread.comments[0] as FakeThread["comments"][number];
    run("codeithax.notes.edit", comment);
    comment.body = "half typed";
    notes.push(note("n2", "f", "open"));
    // Adding a note on a symbol the server no longer has is refused: the draft stays.
    const draft = new FakeThread(Uri.file("/proj/pkg/m.py"), new Range(3, 0, 3, 0), []);
    refuseNotes = true;
    await run("codeithax.notes.add", { thread: draft, text: "why?" });
    expect([draft.disposed, fake.infos, fake.clipboard]).toEqual([
      false,
      ["Code-Ithax: the note was not added; its text is on the clipboard."],
      "why?",
    ]);
    // The read that followed kept the note being edited and showed the new one.
    expect(thread.disposed).toBe(false);
    expect(comment.body).toBe("half typed");
    expect(live().map((t) => t.comments[0]?.noteId)).toEqual(["n1", "n2"]);
    // Saving from the editor sends the text, and the thread comes back from the server in Preview.
    comment.body = new MarkdownString("typed in full");
    await run("codeithax.notes.save", comment);
    expect(noteCalls.at(-1)).toEqual(["PATCH", "n1", { body: "typed in full" }]);
    expect(thread.disposed).toBe(true);
    expect(live().map((t) => [t.comments[0]?.noteId, t.comments[0]?.mode])).toEqual([
      ["n1", 1],
      ["n2", 1],
    ]);
  });

  it("keeps the threads of a file in a hidden tab current, and drops them when it closes", async () => {
    await serverRuns();
    const m = new FakeEditor(doc("/proj/pkg/m.py"), { active: new Position(0, 0) });
    fake.editors = [m];
    activate({ subscriptions: [] } as never);
    await vi.waitFor(() => expect(live()).toHaveLength(1));
    const first = live()[0] as FakeThread;
    fake.editors = []; // another tab is in front: m.py is open but not in view
    notes.push(note("n2", "f", "open"));
    fake.save?.();
    await vi.waitFor(() => expect(live().map((t) => t.comments[0]?.noteId)).toEqual(["n1", "n2"]), { timeout: 3000 });
    expect(first.disposed).toBe(true);
    fake.close?.({ uri: m.document.uri });
    expect(live()).toEqual([]);
  });

  it("drops a note being edited when the server deleted it, and says so", async () => {
    await serverRuns();
    fake.editors = [new FakeEditor(doc("/proj/pkg/m.py"), { active: new Position(0, 0) })];
    activate({ subscriptions: [] } as never);
    await vi.waitFor(() => expect(live()).toHaveLength(1));
    const thread = live()[0] as FakeThread;
    (fake.commands.get("codeithax.notes.edit") as unknown as (a: unknown) => void)(thread.comments[0]);
    notes = [];
    fake.save?.(); // a read follows a save
    await vi.waitFor(() => expect(thread.disposed).toBe(true), { timeout: 3000 });
    expect(fake.infos).toEqual(["Code-Ithax: a note you were editing was deleted or moved."]);
  });

  it("reads notes, marks and lenses again when the server says notes changed", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const sockets: { url: string; init: { headers: Record<string, string> }; socket: Record<string, unknown> }[] = [];
    vi.stubGlobal(
      "WebSocket",
      class {
        sent: string[] = [];
        onopen: (() => void) | null = null;
        onmessage: ((m: { data: string }) => void) | null = null;
        onclose: (() => void) | null = null;
        constructor(url: string, init: { headers: Record<string, string> }) {
          sockets.push({ url, init, socket: this as unknown as Record<string, unknown> });
        }
        send(data: string) {
          this.sent.push(data);
        }
        close() {}
      },
    );
    try {
      await serverRuns();
      activate({ subscriptions: [] } as never);
      await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py")); // connects
      await vi.advanceTimersByTimeAsync(5000); // the listener finds the connected server
      expect(sockets.map((s) => [s.url, s.init.headers])).toEqual([
        ["ws://127.0.0.1:5123/api/v1/events", { Authorization: "Bearer tok" }],
      ]);
      const socket = sockets[0]?.socket as {
        onopen: () => void;
        onmessage: (m: { data: string }) => void;
        sent: string[];
      };
      socket.onopen();
      expect(socket.sent).toEqual(['{"type":"hello"}']);
      const changed = EventEmitter.all[0];
      const before = changed?.fired ?? 0;
      socket.onmessage({ data: JSON.stringify({ type: "job.progress" }) }); // not about notes or marks
      await vi.advanceTimersByTimeAsync(300);
      expect(changed?.fired).toBe(before);
      socket.onmessage({ data: JSON.stringify({ type: "note.updated", data: { notes: ["n1"] } }) });
      socket.onmessage({ data: JSON.stringify({ type: "note.deleted", data: { notes: ["n2"] } }) });
      await vi.advanceTimersByTimeAsync(300);
      expect(changed?.fired).toBe(before + 1); // once for the burst
    } finally {
      vi.useRealTimers();
    }
  });

  it("stops before the next folder's run when the run is stopped during the first", async () => {
    await serverRuns();
    fake.folders.push({ uri: Uri.file("/proj2"), name: "proj2", index: 1 });
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    let requested = false;
    let stop: (() => void) | null = null;
    const token = {
      get isCancellationRequested() {
        return requested;
      },
      onCancellationRequested: (f: () => void) => {
        stop = f;
        return { dispose() {} };
      },
    };
    onJobPoll = () => {
      requested = true;
      stop?.();
      runState = "cancelled";
    };
    await c?.runHandler?.({ include: [...(c?.items.map.values() ?? [])] }, token);
    expect([ranIn, cancelled]).toEqual([["w1"], ["w1:j2"]]); // folder 2's job never started
    expect(c?.reported.filter(([what]) => what === "errored").map(([, id, why]) => [id, why])).toEqual([
      ["w1/tests/test_m.py::test_f", "The run was cancelled."],
      ["w1/tests/test_m.py::test_g", "The run was cancelled."],
      ["w2/tests/test_m.py::test_f", "The run was cancelled."],
      ["w2/tests/test_m.py::test_g", "The run was cancelled."],
    ]);
  });

  it("runs only what is chosen, and reports no old result for a test the job did not run", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    const file = c?.items.map.get("w1/")?.children.map.get("w1/file:tests/test_m.py");
    const g = file?.children.map.get("w1/tests/test_m.py::test_g");
    const none = { onCancellationRequested: () => ({ dispose() {} }) };
    await c?.runHandler?.({ include: file ? [file] : [], exclude: g ? [g] : [] }, none);
    expect(ran).toEqual(["tests/test_m.py::test_f"]);
    expect(c?.reported.map(([what, id]) => [what, id])).toEqual([
      ["started", "w1/tests/test_m.py::test_f"],
      ["passed", "w1/tests/test_m.py::test_f"],
      ["end", ""],
    ]);
    // test_g was run once, long ago; the server leaves it out of this run (deselected).
    staleRunAt = "2026-12-01T00:00:00Z";
    deselected = ["tests/test_m.py::test_g"];
    await c?.resolveHandler?.();
    c?.reported.splice(0);
    await c?.runHandler?.({ include: file ? [file] : [] }, none);
    expect(c?.reported.filter(([what]) => what !== "started")).toEqual([
      ["passed", "w1/tests/test_m.py::test_f"],
      ["errored", "w1/tests/test_m.py::test_g", "The run gave no result."],
      ["end", ""],
    ]);
    // Another client ran test_g after the list was read: its result is not this run's either.
    staleRunAt = "2026-12-05T00:00:00Z";
    c?.reported.splice(0);
    await c?.runHandler?.({ include: file ? [file] : [] }, none);
    expect(c?.reported.filter(([what]) => what !== "started")).toEqual([
      ["passed", "w1/tests/test_m.py::test_f"],
      ["errored", "w1/tests/test_m.py::test_g", "The run gave no result."],
      ["end", ""],
    ]);
  });

  it("says a run failed when its job failed", async () => {
    await serverRuns();
    runState = "failed";
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    const file = c?.items.map.get("w1/")?.children.map.get("w1/file:tests/test_m.py");
    await c?.runHandler?.({ include: file ? [file] : [] }, { onCancellationRequested: () => ({ dispose() {} }) });
    expect(c?.reported.filter(([what]) => what === "errored").map(([, , why]) => why)).toEqual([
      "The run failed; see Index status.",
      "The run failed; see Index status.",
    ]);
  });

  it("lists an untrusted folder's known tests on Refresh, says why discovery was refused, and keeps the connection", async () => {
    await serverRuns();
    untrusted = true;
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.refreshHandler?.();
    expect(fake.warnings).toEqual(["Code-Ithax: trust this folder to run its code"]);
    expect(fake.status.text).toBe("$(type-hierarchy) Code-Ithax");
    expect(c?.items.map.get("w1/")?.children.map.size).toBe(1); // still listed
    expect(indexed).toBe(1); // not reconnected: the folder was opened once
  });

  it("offers `codeithax mcp` to VS Code's agents with the editor's secrets unset", async () => {
    vi.stubEnv("SECRET_TOKEN", "s3cret");
    fake.userSettings["server.command"] = ["uvx", "codeithax"];
    activate({ subscriptions: [] } as never);
    const [def] = fake.mcpProvider?.provideMcpServerDefinitions() ?? [];
    expect([def?.label, def?.command, def?.args]).toEqual(["Code-Ithax", "uvx", ["codeithax", "mcp"]]);
    expect(def?.env.SECRET_TOKEN).toBeNull();
    expect(def?.env.PATH).toBe(process.env.PATH);
    expect(def?.cwd?.fsPath).toBe(homedir()); // never the project's folder (ADR-18)
    fake.settings["mcp.enabled"] = false;
    expect(fake.mcpProvider?.provideMcpServerDefinitions()).toEqual([]);
    // VS Code asks again when the setting or the server command changes.
    const mcpChanged = EventEmitter.all[1];
    fake.configChanged?.("codeithax.mcp.enabled");
    fake.configChanged?.("codeithax.server.command");
    fake.configChanged?.("codeithax.gutter.enabled");
    expect(mcpChanged?.fired).toBe(2);
  });

  it("never starts a server when starting is turned off", async () => {
    fake.settings["server.start"] = false;
    activate({ subscriptions: [] } as never);
    await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"));
    expect(fake.warnings).toEqual(["No Code-Ithax server is running. Start one with: codeithax serve"]);
  });
});

describe("AI on the plan the person has in VS Code (ADR-97)", () => {
  const start = async (server = true) => {
    if (server) await serverRuns();
    const kept = new Map<string, unknown>();
    const globalState = {
      get: (k: string) => kept.get(k),
      update: async (k: string, v: unknown) => void kept.set(k, v),
    };
    activate({ subscriptions: [], globalState, extensionUri: Uri.file("/ext") } as never);
    return (name: string) => fake.commands.get(`codeithax.ai.${name}`)?.() as unknown as Promise<void>;
  };

  it("explains the picked error with the only model, and opens it with the causes", async () => {
    const run = await start();
    const model = new FakeModel("m1", "GPT");
    fake.models = [model];
    fake.pickAt = 1;
    await run("explainError");
    expect(fake.quickPicks.map((p) => p.labels)).toEqual([["$(clippy) The stack trace on the clipboard", "KeyError"]]);
    expect(model.sent).toEqual(["Explain.\n\n/api/v1/ws/w1/errors/e1/prompt"]);
    expect(posted).toEqual([
      ["/api/v1/ws/w1/errors/e1/answer", { answer: "an answer", model: "GPT", suspects: ["py:a:f"] }],
    ]);
    expect(fake.panels[0]?.webview.html).toContain('data-to="/errors?error=e1"');
  });

  it("says each time that no server is running", async () => {
    fake.settings["server.start"] = false;
    const run = await start(false);
    for (const command of ["explainError", "explainError", "writeSummary", "writeSummary"]) await run(command);
    expect(fake.warnings).toEqual(Array(4).fill("No Code-Ithax server is running. Start one with: codeithax serve"));
  });

  it("traces the clipboard first, and says when it holds no stack trace", async () => {
    const run = await start();
    fake.models = [new FakeModel("m1", "GPT")];
    fake.clipboard = "hello";
    await run("explainError");
    expect(fake.warnings).toEqual(["Code-Ithax: no traceback in the text"]);
    expect(posted.map(([what]) => what)).toEqual(["trace"]);
    fake.clipboard = "Traceback ...";
    await run("explainError");
    expect(posted.at(-1)?.[0]).toBe("/api/v1/ws/w1/errors/e2/answer");
  });

  it("writes a draft of the folder typed, asking which model and putting the last one first", async () => {
    const run = await start();
    fake.models = [new FakeModel("m1", "GPT"), new FakeModel("m2", "Claude")];
    fake.typed = " src/api ";
    fake.pickAt = 1;
    await run("writeSummary");
    const body = { path: "src/api", source_hash: "s1", doc_hash: null, answer: "an answer", model: "Claude" };
    expect(posted).toEqual([["/api/v1/ws/w1/summaries/answer", body]]);
    expect(fake.panels[0]?.webview.html).toContain('data-to="/summaries?summary=sum1"');
    fake.pickAt = undefined; // closed: nothing is sent
    await run("writeSummary");
    expect(fake.quickPicks.at(-1)?.labels).toEqual(["Claude", "GPT"]);
    fake.typed = undefined;
    await run("writeSummary");
    expect(fake.quickPicks).toHaveLength(2);
    expect(posted).toHaveLength(1);
  });

  it("saves nothing without a model, trust, consent or room, or once stopped, and says why", async () => {
    const run = await start();
    const last = async () => {
      await run("explainError");
      return fake.warnings.at(-1);
    };
    fake.pickAt = 1;
    expect(await last()).toMatch(/no AI model to use. Sign in to GitHub Copilot/);
    const model = new FakeModel("m1", "GPT");
    fake.models = [model];
    untrusted = true;
    expect(await last()).toBe("Code-Ithax: trust this folder first");
    const said = fake.warnings.length;
    await last(); // asked for again, it is said again
    expect(fake.warnings.slice(said)).toEqual(["Code-Ithax: trust this folder first"]);
    untrusted = false;
    model.tokens = 1001;
    expect(await last()).toMatch(/too long for GPT/);
    expect(model.sent).toEqual([]); // none of these reached the model
    model.tokens = 10;
    const fails = (e: Error) => {
      model.answer = () => {
        throw e;
      };
    };
    fails(new LanguageModelError("no", "NoPermissions"));
    expect(await last()).toMatch(/was not allowed to use GPT/);
    fails(new LanguageModelError("Quota exceeded.", "Blocked"));
    expect(await last()).toMatch(/limit may be used up. Quota exceeded\.$/);
    fails(new Error("offline"));
    expect(await last()).toBe("Code-Ithax: GPT did not answer. offline");
    const before = fake.warnings.length;
    model.answer = () => {
      if (fake.progress) fake.progress.token.isCancellationRequested = true;
      return ["half"];
    };
    await run("explainError");
    expect(fake.warnings).toHaveLength(before); // the person stopped it: nothing to say
    expect(posted).toEqual([]);
    expect(fake.panels).toEqual([]);
  });
});
