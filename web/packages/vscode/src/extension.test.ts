import { mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { activate } from "./extension.ts";
import { type CodeLens, fake, type Hover, Uri } from "./testing/vscode.ts";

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
  switch (url.pathname) {
    case "/api/v1/hello":
      return json({ version: "0.9", api_version: "1.0" });
    case "/api/v1/ws":
      return json({ id: "w1", name: "proj", root: "/proj", trusted: false, watch: "on", counts: {} });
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
      return json({ items: [] });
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
beforeEach(async () => {
  fake.reset();
  fake.folders = [{ uri: Uri.file("/proj"), name: "proj", index: 0 }];
  runtime = await mkdtemp(join(tmpdir(), "cix-"));
  vi.stubEnv("XDG_RUNTIME_DIR", runtime);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request) => {
      const url = new URL(input.url);
      if (url.port !== "5123") throw new TypeError("fetch failed");
      if (input.headers.get("Authorization") !== "Bearer tok") return json({ status: 401 }, 401);
      return server(url, input);
    }),
  );
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

const serverRuns = async () => {
  await import("node:fs/promises").then((fs) => fs.mkdir(join(runtime, "codeithax"), { recursive: true }));
  await writeFile(
    join(runtime, "codeithax", "server.json"),
    JSON.stringify({ pid: 1, port: 5123, token: "tok", version: "0.9" }),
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
      "no tests",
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
      "**Code-Ithax** function `pkg.m.f`\n\nResolved by import, high confidence.\n\n1 caller, 0 callees, no tests.",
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

  it("never starts a server when starting is turned off", async () => {
    fake.settings["server.start"] = false;
    activate({ subscriptions: [] } as never);
    await fake.lensProvider?.provideCodeLenses?.(doc("/proj/pkg/m.py"));
    expect(fake.warnings).toEqual(["No Code-Ithax server is running. Start one with: codeithax serve"]);
  });
});
