import { mkdir, mkdtemp, writeFile } from "node:fs/promises";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { activate } from "./extension.ts";
import { type CodeLens, EventEmitter, FakeEditor, fake, type Hover, Position, Uri } from "./testing/vscode.ts";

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
    case "/api/v1/ws/w1/notes":
      expect([q.get("prefix"), q.get("status")]).toEqual(["pkg/m.py", "open"]);
      return json({ total: 1, items: [{ anchor_symbol: "area" }] });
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
        last_run_at: null,
        last_duration_ms: ran.length ? 12 : null,
        collect_error: null,
        params: {},
        symbol_id: null,
      });
      const all = second
        ? [t("tests/test_m.py::test_f", 2, "failed", "assert 3 == 4"), t("tests/test_m.py::test_g", 6, "passed")]
        : [t("tests/test_m.py::test_f", 2, "passed"), t("tests/test_m.py::test_g", 6, "failed", "assert 1 == 2")];
      const offset = Number(q.get("offset") ?? 0);
      return json({ total: all.length, offset, items: all.slice(offset, offset + 1) }); // one per page
    }
    case "/api/v1/ws/w1/tests/discover":
      discovered++;
      return json({ job_id: "j2" });
    case "/api/v1/ws/w1/tests/status":
      return json({ symbols: { f: "failing", area: "passing" } });
    case "/api/v1/ws/w1/tests/unreached":
      return json({ items: [{ path: q.get("prefix"), missing: [4, 5] }] });
    case "/api/v1/ws/w1/tests/run":
      return request.json().then((body) => {
        ran.push(...(body as { test_ids: string[] }).test_ids);
        return json({ job_id: "j2" });
      });
    case "/api/v1/ws/w1/jobs/j2":
      onJobPoll?.();
      return json({ state: runState });
    case "/api/v1/ws/w1/definition":
      expect([q.get("path"), q.get("line"), q.get("column")]).toEqual(["pkg/a.py", "9", "6"]);
      return json({
        path: "pkg/a.py",
        line: 9,
        column: 6,
        name: "f",
        match: "reference",
        symbol: sym("f", "function", 3),
        confidence: "high",
        how: "import",
      });
  }
  void request;
  return json({ status: 404 }, 404);
}

let runtime: string;
let refuseOpen = false;
let ran: string[] = [];
let firstWs = "w1";
let discovered = 0;
let runState = "done";
let indexed = 0;
let token = "tok";
let cancelled: string[] = [];
let onJobPoll: (() => void) | null = null;
beforeEach(async () => {
  cancelled = [];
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

  it("opens the symbol at the cursor in the browser app, signed in", async () => {
    await serverRuns();
    fake.active = new FakeEditor(doc("/proj/pkg/a.py", "😀 = f()"), { active: new Position(8, 6) });
    activate({ subscriptions: [] } as never);
    await fake.commands.get("codeithax.show.graph")?.();
    const url = new URL(fake.opened[0] ?? "");
    expect([url.host, url.pathname, url.searchParams.get("token"), url.searchParams.get("next")]).toEqual([
      "127.0.0.1:5123",
      "/launch",
      "tok",
      "/explorer?symbol=f",
    ]);
    fake.active = undefined;
    await fake.commands.get("codeithax.show.impact")?.();
    expect(fake.opened).toHaveLength(1);
    expect(fake.infos).toEqual(["Code-Ithax: put the cursor in an indexed symbol first."]);
  });

  it("does not open another project's page in the browser app", async () => {
    await serverRuns();
    firstWs = "w0";
    fake.active = new FakeEditor(doc("/proj/pkg/a.py", "😀 = f()"), { active: new Position(8, 6) });
    activate({ subscriptions: [] } as never);
    await fake.commands.get("codeithax.show.graph")?.();
    expect(fake.opened).toEqual([]);
    expect(fake.infos[0]).toMatch(/^Code-Ithax: the browser app shows other, not this folder\./);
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
    const root = c?.items.map.get("w1\u0000");
    const file = root?.children.map.get("w1\u0000file:tests/test_m.py");
    expect([root?.label, file?.label, file?.uri?.fsPath]).toEqual(["proj", "tests/test_m.py", "/proj/tests/test_m.py"]);
    expect([...(file?.children.map.values() ?? [])].map((i) => [i.label, i.range?.start.line])).toEqual([
      ["test_f", 1],
      ["test_g", 5],
    ]);
    expect(discovered).toBe(0); // listing never runs project code; Refresh discovers
    await c?.refreshHandler?.();
    expect(discovered).toBe(1);
  });

  it("runs the chosen tests through the server and reports each result", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    const file = c?.items.map.get("w1\u0000")?.children.map.get("w1\u0000file:tests/test_m.py");
    await c?.runHandler?.({ include: file ? [file] : [] }, { onCancellationRequested: () => ({ dispose() {} }) });
    expect(ran).toEqual(["tests/test_m.py::test_f", "tests/test_m.py::test_g"]);
    expect(c?.reported).toEqual([
      ["started", "w1\u0000tests/test_m.py::test_f"],
      ["started", "w1\u0000tests/test_m.py::test_g"],
      ["passed", "w1\u0000tests/test_m.py::test_f"],
      ["failed", "w1\u0000tests/test_m.py::test_g", "assert 1 == 2"],
      ["end", ""],
    ]);
  });

  it("reports each folder's results on that folder's tests when two folders share test IDs", async () => {
    await serverRuns();
    fake.folders.push({ uri: Uri.file("/proj2"), name: "proj2", index: 1 });
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    const files = ["w1", "w2"].map((ws) =>
      c?.items.map.get(`${ws}\u0000`)?.children.map.get(`${ws}\u0000file:tests/test_m.py`),
    );
    await c?.runHandler?.(
      { include: files.flatMap((f) => (f ? [f] : [])) },
      { onCancellationRequested: () => ({ dispose() {} }) },
    );
    expect(c?.reported.filter(([what]) => what !== "started")).toEqual([
      ["passed", "w1\u0000tests/test_m.py::test_f"],
      ["failed", "w1\u0000tests/test_m.py::test_g", "assert 1 == 2"],
      ["failed", "w2\u0000tests/test_m.py::test_f", "assert 3 == 4"],
      ["passed", "w2\u0000tests/test_m.py::test_g"],
      ["end", ""],
    ]);
  });

  it("cancels the server's job when the run is stopped, and reports no stale results", async () => {
    await serverRuns();
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    const file = c?.items.map.get("w1\u0000")?.children.map.get("w1\u0000file:tests/test_m.py");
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
      ["errored", "w1\u0000tests/test_m.py::test_f", "The run was cancelled."],
      ["errored", "w1\u0000tests/test_m.py::test_g", "The run was cancelled."],
      ["end", ""],
    ]);
  });

  it("drops a removed folder's tests from the Testing view", async () => {
    await serverRuns();
    fake.folders.push({ uri: Uri.file("/proj2"), name: "proj2", index: 1 });
    activate({ subscriptions: [] } as never);
    const c = fake.testController;
    await c?.resolveHandler?.();
    expect([...(c?.items.map.keys() ?? [])]).toEqual(["w1\u0000", "w2\u0000"]);
    fake.folders.pop();
    await c?.resolveHandler?.();
    expect([...(c?.items.map.keys() ?? [])]).toEqual(["w1\u0000"]);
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
  });

  it("never starts a server when starting is turned off", async () => {
    fake.settings["server.start"] = false;
    activate({ subscriptions: [] } as never);
    await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"));
    expect(fake.warnings).toEqual(["No Code-Ithax server is running. Start one with: codeithax serve"]);
  });
});
