import { createApiClient } from "@codeithax/api-client";
import { ApiContext } from "@codeithax/ui-core/api.tsx";
import { useLive } from "@codeithax/ui-core/live.ts";
import type { FileItem, OutlineItem } from "@codeithax/ui-core/model.ts";
import { buildCallTree, pruneCalls } from "@codeithax/ui-core/views/explorer/CallTree.tsx";
import { buildTree, filterOutline } from "@codeithax/ui-core/views/explorer/FileTree.tsx";
import { NO_FILTERS } from "@codeithax/ui-core/views/explorer/FocusFilters.tsx";
import { scrollFor } from "@codeithax/ui-core/views/explorer/FocusGraph.tsx";
import { changeWords, HISTORY_LIMIT, localDate } from "@codeithax/ui-core/views/explorer/History.tsx";
import { showCommand } from "@codeithax/ui-core/views/explorer/OpenInEditor.tsx";
import { References } from "@codeithax/ui-core/views/explorer/References.tsx";
import { IDENT } from "@codeithax/ui-core/views/explorer/SourceNames.tsx";
import { breakable, SUMMARY_SHOWN, splitDocstring } from "@codeithax/ui-core/views/explorer/SymbolInspector.tsx";
import { resetFilesPane } from "@codeithax/ui-core/views/files/FilesPane.tsx";
import { countMarks } from "@codeithax/ui-core/views/notes/marks.tsx";
import { withCode } from "@codeithax/ui-core/views/withCode.tsx";
import { focusManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { App } from "../../App.tsx";
import { aloud } from "../../aloud.ts";
import { withMotion } from "../../frames.ts";
import { filter } from "./filterBar.ts";
import { openTab } from "./inspectorTabs.ts";

const sym = (name: string, kind = "function") => ({
  id: `py:app/area.py:${name}`,
  kind,
  name,
  qualname: name,
  path: "app/area.py",
  lang: "py",
  start_line: 3,
  end_line: 9,
  signature: `def ${name}(w, h)`,
  docstring: "Area of a rectangle.",
  parent_id: null,
  is_test: false,
});

type Options = {
  startHere?: boolean; // the project has a README and an order to read its files in
  noCode?: boolean; // no file the index reads
  client?: QueryClient;
  workspaces?: { id: string; name: string; root: string }[];
  definition?: Record<string, unknown>;
  docstring?: string; // the symbol's docstring, in place of sym()'s one line
  docs?: { path: string; line: number; heading: string; text: string }[] | 500; // passages that name the symbol
  stale?: boolean;
  symbolStatus?: number;
  extraEdge?: boolean;
  outline?: "empty" | "module" | 404 | 500;
  editorCommand?: string[];
  editorOpen?: 422;
  editorLinks?: 404 | 500;
  editorSettings?: 500;
  testStatus?: 500;
  history?: ReturnType<typeof createMemoryHistory>;
  git?: { walked: number; status?: 500; changes?: "none" | "many" | "exact"; walkFails?: boolean; reads?: number }; // the symbol history the server holds
  classCase?: boolean; // class Cli in main.py, whose start and stop call the focus
  precise?: boolean; // the server can run the Jedi check
  foldCase?: boolean; // main.py holds run and cli; every link is high but cli -> run, inside main.py
  // open notes on total_area (two, one needing review) and run; a resolved one on area. "members" also
  // puts the method area at line 4 of Shape as Shape.area, with an open note on it and one on Shape.
  // "ts" adds an open note on a TypeScript symbol under app/ (in a file the tree does not list).
  // "block" adds an open note on total_area's block at line 4.
  notes?: boolean | "members" | "ts" | "block";
  // Custom node styles the server holds, by symbol id; PUT and DELETE change it and are recorded.
  // Bookmarks the server holds; POST adds one.
  bookmarks?: { anchor_symbol: string; id: string; category?: string; anchor_state?: string }[];
  styleDeleteFails?: boolean;
  flowsCut?: boolean; // the flows through a symbol were cut at a cap
  focusGate?: { wait?: Promise<void> }; // the focus graph waits for this
  flowsFail?: boolean; // the flows through a symbol cannot be read
  styles?: {
    // A PUT waits for this before it answers, to see the form while the write is under way.
    gate?: Promise<void>;
    held: Record<string, { label: string | null; color: string | null; tooltip: string | null }>;
    writes: { method: string; id: string | null; body?: unknown }[];
  };
};

function setup(path = "/explorer", opts: Options = {}) {
  const requests: URL[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    requests.push(url);
    if (url.pathname.endsWith("/graph/focus")) await opts.focusGate?.wait;
    if (url.pathname === "/api/v1/ws/w1/bookmarks" && opts.bookmarks) {
      const json = (b: unknown, status = 200) =>
        new Response(JSON.stringify(b), { status, headers: { "content-type": "application/json" } });
      if (req.method === "POST") {
        const { symbol_id } = (await req.json()) as { symbol_id: string };
        const b = { id: `b${opts.bookmarks.length + 1}`, anchor_symbol: symbol_id };
        opts.bookmarks.push(b);
        return json(
          { ...b, category: null, comment: null, created_at: "", updated_at: "", anchor_state: "attached" },
          201,
        );
      }
      const id = url.searchParams.get("id");
      const items = opts.bookmarks
        .filter((b) => !id || b.anchor_symbol === id)
        .map((b) => ({
          category: null,
          comment: null,
          created_at: "",
          updated_at: "",
          anchor_state: "attached",
          ...b,
        }));
      return json({ items, total: items.length, categories: [] });
    }
    if (url.pathname === "/api/v1/ws/w1/node-styles" && opts.styles && req.method !== "GET") {
      const id = url.searchParams.get("id");
      const held = opts.styles.held;
      if (req.method === "DELETE" && opts.styleDeleteFails)
        return new Response(JSON.stringify({ status: 500, detail: "disk full" }), {
          status: 500,
          headers: { "content-type": "application/problem+json" },
        });
      if (req.method === "DELETE") {
        opts.styles.writes.push({ method: "DELETE", id });
        if (id) delete held[id];
        return new Response(null, { status: 204 });
      }
      const body = (await req.json()) as { label?: string; color?: string; tooltip?: string };
      await opts.styles.gate;
      opts.styles.writes.push({ method: req.method, id, body });
      const style = { label: body.label || null, color: body.color || null, tooltip: body.tooltip || null };
      if (id) held[id] = style;
      return new Response(JSON.stringify({ symbol_id: id, ...style }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    // With include_disputed, the server also returns guess -> the symbol, a call Jedi disputed.
    const withDisputed = url.searchParams.get("include_disputed") === "true";
    const body = (() => {
      // A second workspace (opts.workspaces) holds the same files as the first.
      switch (url.pathname.replace("/api/v1/ws/w2/", "/api/v1/ws/w1/")) {
        case "/api/v1/hello":
          return { version: "0.1.0", ...(opts.precise ? { capabilities: ["index.precise"] } : {}) };
        case "/api/v1/ws":
          return opts.workspaces ?? [{ id: "w1", name: "shapes", root: "/src/shapes" }];
        case "/api/v1/ws/w1/impact":
          return {
            ...{ changed: [], unindexed: [], unread: [], removed: [], affected: [], flows: [], tests: [] },
            ...{ truncated: false, unfollowed: 0, hidden: { disputed: 0, low_confidence: 0 } },
          };
        case "/api/v1/ws/w1/start-here": {
          if (!opts.startHere) return null;
          const step = (path: string, why: unknown) => ({ label: path, path, kind: "file", symbol_id: null, why });
          const part = { label: "The web part", path: "web", kind: "folder", symbol_id: null, why: null };
          const more = ["a", "b", "c", "d", "e"].map((n) => step(`app/${n}.py`, null));
          return {
            ...{
              path: "",
              found: true,
              source: "code",
              doc_path: "",
              truncated: false,
              about: "Shapes measures shapes.",
            },
            steps: [step("web/area.ts", { kind: "main", name: null, count: 1 }), part, ...more],
          };
        }
        case "/api/v1/ws/w1/files": {
          if (opts.noCode) return { counts: { fresh: 0, stale: 0, failed: 0, skipped: 0 }, items: [] };
          // Three files over two pages: the client must follow the server's counts, not page size.
          const all = [
            { path: "app/area.py", lang: "py", status: "fresh" },
            { path: "web/area.ts", lang: "ts", status: "fresh" },
            { path: "web/more.ts", lang: "ts", status: "fresh" },
          ];
          const offset = Number(url.searchParams.get("offset") ?? 0);
          return {
            counts: { fresh: 3, stale: 0, failed: 0, skipped: 0 },
            items: offset === 0 ? all.slice(0, 2) : all.slice(2),
          };
        }
        case "/api/v1/ws/w1/symbols":
          return { items: [sym("total_area")] };
        case "/api/v1/ws/w1/symbol/docs":
          return opts.docs === 500 ? {} : { items: opts.docs ?? [], total: opts.docs?.length ? 3 : 0 };
        case "/api/v1/ws/w1/tests/status":
          return { symbols: { "py:main.py:run": "failing", "py:app/area.py:area": "passing" } };
        case "/api/v1/ws/w1/tests/for":
          return {
            items: [
              {
                ...{
                  id: "pytest:tests/test_area.py::test_total",
                  symbol_id: "py:tests/test_area.py:test_total",
                  framework: "pytest",
                  file: "tests/test_area.py",
                  line: 3,
                  params: {},
                  state: "runnable",
                  collect_error: null,
                  last_status: "failed",
                  last_duration_ms: 5,
                  last_message: "assert 1 == 2",
                  last_run_at: null,
                },
                link_confidence: "high",
                link_types: ["naming"],
              },
            ],
          };
        case "/api/v1/ws/w1/errors": // asked by the Tests screen, for a failed test's error
          return { items: [], total: 0 };
        case "/api/v1/ws/w1/tests":
          return {
            total: 1,
            offset: 0,
            items: [
              {
                id: "pytest:tests/test_area.py::test_total",
                symbol_id: "py:tests/test_area.py:test_total",
                framework: "pytest",
                file: "tests/test_area.py",
                line: 3,
                params: {},
                state: "runnable",
                collect_error: null,
                last_status: "failed",
                last_duration_ms: 5,
                last_message: "assert 1 == 2",
                last_run_at: null,
              },
            ],
          };
        case "/api/v1/ws/w1/symbol":
          return {
            ...sym(url.searchParams.get("id")?.split(":").pop() ?? "total_area"),
            ...(url.searchParams.get("id")?.endsWith(":doubted") ? { disputed: { calls_in: 1, calls_out: 2 } } : {}),
            ...(opts.docstring ? { docstring: opts.docstring } : {}),
            children: [],
            callers: [
              ...(withDisputed
                ? [
                    {
                      other_id: "py:main.py:guess",
                      other_name: "guess",
                      other_path: "main.py",
                      other_kind: "function",
                      other_parent: null,
                      kind: "calls",
                      confidence: "low",
                      resolver: "naming",
                      line: 9,
                      args: null,
                      disputed: true,
                    },
                  ]
                : []),
              {
                other_id: "py:main.py:run",
                other_name: "run",
                other_path: "main.py",
                other_kind: "function",
                kind: "calls",
                confidence: "low",
                resolver: "treesitter",
                line: 4,
                args: null,
              },
            ],
            callees: [
              {
                other_id: "py:app/area.py:area",
                other_name: "area",
                other_path: "app/area.py",
                other_kind: "method",
                kind: "calls",
                confidence: "high",
                resolver: "jedi",
                line: 7,
                args: null,
              },
              ...(opts.extraEdge
                ? [
                    {
                      other_id: "py:app/deco.py:cached",
                      other_name: "cached",
                      other_path: "app/deco.py",
                      other_kind: "function",
                      kind: "decorated_by",
                      confidence: "medium",
                      resolver: "treesitter",
                      line: 2,
                      args: null,
                    },
                  ]
                : []),
            ],
          };
        case "/api/v1/ws/w1/graph/export":
          return {
            format: url.searchParams.get("format"),
            media_type: "text/vnd.mermaid",
            filename: "total_area.mmd",
            nodes: 4,
            edges: 3,
            truncated: false,
            text: "flowchart LR",
          };
        case "/api/v1/ws/w1/graph/focus": {
          const root = url.searchParams.get("id") ?? "";
          const node = (id: string, name: string, path: string, hop: number, kind = "function") => ({
            id,
            name,
            kind,
            path,
            hop,
          });
          if (root.endsWith(":lonely"))
            return { root, hops: 1, nodes: [node(root, "lonely", "app/area.py", 0)], edges: [], truncated: false };
          return {
            root,
            hops: Number(url.searchParams.get("hops") ?? 2),
            nodes: [
              node(root, root.split(":").pop() ?? "", "app/area.py", 0),
              node("py:main.py:run", "run", "main.py", 1),
              node("py:app/area.py:area", "area", "app/area.py", 1),
              node("py:tests/test_area.py:test_total", "test_total", "tests/test_area.py", 1, "test"),
              ...(opts.foldCase ? [node("py:main.py:cli", "cli", "main.py", 1)] : []),
              ...(withDisputed ? [node("py:main.py:guess", "guess", "main.py", 1)] : []),
              ...(opts.classCase
                ? [
                    { ...node("py:main.py:Cli.start", "start", "main.py", 1, "method"), parent: "py:main.py:Cli" },
                    { ...node("py:main.py:Cli.stop", "stop", "main.py", 1, "method"), parent: "py:main.py:Cli" },
                  ]
                : []),
            ].filter((node, i) => i === 0 || node.id !== root), // the symbol in focus once
            edges: [
              ...(opts.foldCase
                ? [
                    { src: "py:main.py:run", dst: root, kind: "calls", confidence: "high", resolver: "jedi", line: 4 },
                    { src: "py:main.py:cli", dst: root, kind: "calls", confidence: "high", resolver: "jedi", line: 9 },
                    {
                      src: "py:main.py:cli",
                      dst: "py:main.py:run",
                      kind: "calls",
                      confidence: "low",
                      resolver: "naming",
                      line: 8,
                    },
                    {
                      src: root,
                      dst: "py:app/area.py:area",
                      kind: "calls",
                      confidence: "high",
                      resolver: "jedi",
                      line: 7,
                    },
                  ]
                : [
                    { src: "py:main.py:run", dst: root, kind: "calls", confidence: "low", resolver: "naming", line: 4 },
                    {
                      src: root,
                      dst: "py:app/area.py:area",
                      kind: "calls",
                      confidence: "high",
                      resolver: "jedi",
                      line: 7,
                    },
                    {
                      src: "py:tests/test_area.py:test_total",
                      dst: root,
                      kind: "tests",
                      confidence: "medium",
                      resolver: "treesitter",
                      line: 2,
                    },
                  ]),
              ...(withDisputed
                ? [
                    {
                      src: "py:main.py:guess",
                      dst: root,
                      kind: "calls",
                      confidence: "low",
                      resolver: "naming",
                      line: 9,
                      disputed: true,
                    },
                  ]
                : []),
              ...(opts.classCase
                ? [
                    {
                      src: "py:main.py:Cli.start",
                      dst: root,
                      kind: "calls",
                      confidence: "high",
                      resolver: "jedi",
                      line: 3,
                    },
                    {
                      src: "py:main.py:Cli.stop",
                      dst: root,
                      kind: "calls",
                      confidence: "medium",
                      resolver: "imports",
                      line: 5,
                    },
                  ]
                : []),
            ],
            truncated: (url.searchParams.get("hops") ?? "1") === "1",
          };
        }
        case "/api/v1/ws/w1/node-styles": {
          const items = Object.entries(opts.styles?.held ?? {}).map(([symbol_id, st]) => ({ symbol_id, ...st }));
          return { items, total: items.length };
        }
        case "/api/v1/ws/w1/notes": {
          const n = (id: string, anchor_symbol: string, over: Record<string, unknown> = {}) => ({
            id,
            body: id,
            tags: [],
            status: "open",
            visibility: "shared",
            author: "Ann",
            author_kind: "human",
            created_at: "2026-12-11T10:00:00Z",
            updated_at: "2026-12-11T10:00:00Z",
            anchor_symbol,
            anchor_state: "attached",
            ...over,
          });
          const all = opts.notes
            ? [
                n("n1", "py:app/area.py:total_area"),
                n("n2", "py:app/area.py:total_area", { anchor_state: "needs_review" }),
                n("n3", "py:main.py:run"),
                n("n4", "py:app/area.py:area", { status: "resolved" }),
                ...(opts.notes === "members"
                  ? [n("n5", "py:app/area.py:Shape.area"), n("n6", "py:app/area.py:Shape")]
                  : []),
                ...(opts.notes === "ts" ? [n("n7", "ts:app/gone.ts:f")] : []),
                ...(opts.notes === "block"
                  ? [n("n8", "py:app/area.py:total_area", { block_path: "for[1]", block_lines: [4, 4] })]
                  : []),
              ]
            : [];
          const items = all.filter(
            (x) => !url.searchParams.get("status") || x.status === url.searchParams.get("status"),
          );
          return { items, total: items.length };
        }
        case "/api/v1/ws/w1/source":
          return {
            path: "app/area.py",
            lang: "py",
            start_line: 3,
            end_line: 4,
            total_lines: 9,
            lines: ["def total_area(w, h):", "    return w * h"],
            stale: Boolean(opts.stale),
          };
        case "/api/v1/ws/w1/outline":
          if (opts.outline === "empty") return { path: "app/area.py", items: [] };
          // As the server answers for a Python file: everything stands in its module.
          if (opts.outline === "module")
            return {
              path: "web/area.ts",
              items: [
                {
                  ...sym("area_module", "module"),
                  id: "ts:web/area.ts:<module>",
                  children: [
                    {
                      ...sym("Shape", "class"),
                      children: [
                        { ...sym("width", "method"), children: [] },
                        { ...sym("height", "method"), children: [] },
                      ],
                    },
                    { ...sym("total_area"), children: [] },
                  ],
                },
              ],
            };
          return {
            path: "app/area.py",
            items: [
              {
                ...sym("Shape", "class"),
                children: [
                  opts.notes === "members"
                    ? {
                        ...sym("area", "method"),
                        children: [],
                        id: "py:app/area.py:Shape.area",
                        start_line: 4,
                        parent_id: sym("Shape").id,
                      }
                    : { ...sym("area", "method"), children: [], parent_id: sym("Shape").id },
                ],
              },
              { ...sym("total_area"), children: [] },
            ],
          };
        case "/api/v1/ws/w1/definition":
          return {
            path: "app/area.py",
            line: Number(url.searchParams.get("line")),
            column: Number(url.searchParams.get("column")),
            name: "area",
            match: "reference",
            symbol: { ...sym("area"), id: "py:app/area.py:area" },
            ...opts.definition,
          };
        case "/api/v1/ws/w1/references": {
          const offset = Number(url.searchParams.get("offset") ?? 0);
          const site = (user: string, kind: string, line: number) => ({
            user_id: `py:main.py:${user}`,
            user_name: user,
            path: "main.py",
            line,
            kind,
            confidence: "high",
            resolver: "jedi",
          });
          const kinds = url.searchParams.get("kinds")?.split(",");
          const guess = { ...site("guess", "calls", 9), confidence: "low", resolver: "naming", disputed: true };
          const all = [
            ...(withDisputed ? [guess] : []),
            site("run", "calls", 4),
            site("report", "reads", 9),
            site("setup", "writes", 2),
          ].filter((s) => !kinds || kinds.includes(s.kind));
          const items = offset === 0 ? all.slice(0, 2) : all.slice(2);
          return { symbol_id: "x", total: all.length, limit: 2, offset, items };
        }
        case "/api/v1/ws/w1/symbol/calls": {
          const dir = url.searchParams.get("dir");
          const node = (name: string, depth: number, kind = "function") => ({
            id: `py:m.py:${name}`,
            name,
            path: "m.py",
            kind,
            depth,
          });
          const edge = (src: string, dst: string, confidence: string) => ({
            src: `py:m.py:${src}`,
            dst: `py:m.py:${dst}`,
            confidence,
            resolver: "jedi",
            line: 3,
          });
          return dir === "in"
            ? {
                root: "py:m.py:total_area",
                direction: "in",
                depth: 2,
                nodes: [
                  node("total_area", 0),
                  node("report", 1, "method"),
                  node("main", 2),
                  node("cli", 1),
                  ...(withDisputed ? [node("guess", 1)] : []),
                ],
                edges: [
                  ...(withDisputed
                    ? [{ ...edge("guess", "total_area", "low"), resolver: "naming", disputed: true }]
                    : []),
                  edge("report", "total_area", "high"),
                  edge("main", "report", "low"),
                  edge("cli", "total_area", "high"),
                ],
                truncated: true,
              }
            : { root: "py:m.py:total_area", direction: "out", depth: 1, nodes: [], edges: [], truncated: false };
        }
        case "/api/v1/ws/w1/editor":
          return {
            path: "/src/shapes/app/area.py",
            line: 3,
            column: 1,
            links: {
              vscode: "vscode://file/src/shapes/app/area.py:3:1",
              jetbrains: "idea://open?file=%2Fsrc%2Fshapes%2Fapp%2Farea.py&line=3&column=1",
            },
            command: Boolean(opts.editorCommand),
          };
        case "/api/v1/ws/w1/editor/open":
          return { launched: true, path: "/src/shapes/app/area.py", line: 3 };
        case "/api/v1/settings/editor":
          return { command: opts.editorCommand ?? [] };
        case "/api/v1/ws/w1/flows/trace": {
          // total_area is reached from the command main in two calls, and from a test in one, within 2 calls.
          const id = url.searchParams.get("id") ?? "";
          const depth = Number(url.searchParams.get("depth") ?? 3);
          const step = (name: string, path: string, d: number, covered: boolean) => ({
            id: `py:${path}:${name}`,
            name,
            path,
            kind: "function",
            depth: d,
            covered,
          });
          const ep = (name: string, path: string, kind: string) => ({
            id: `py:${path}:${name}`,
            name,
            path,
            symbol_kind: "function",
            line: 1,
            kind,
            framework: kind === "cli" ? "click" : "pytest",
            detail: "",
            declared_at: { path, line: 1 },
          });
          const at = step("total_area", "app/area.py", 0, true);
          const flows = [
            {
              entry: ep("main", "main.py", "cli"),
              steps: [step("main", "main.py", 0, false), step("run", "main.py", 1, false), { ...at, depth: 2 }],
              // main hands run on by name (ADR-87)
              edges: [{ src: "py:main.py:main", dst: "py:main.py:run", passed: true }],
              confirmed_steps: 1,
              confirmed: false,
            },
            {
              entry: ep("test_total", "tests/test_area.py", "test"),
              steps: [step("test_total", "tests/test_area.py", 0, true), { ...at, depth: 1 }],
              edges: [],
              confirmed_steps: 2,
              confirmed: true,
            },
          ].filter((f) => id === at.id && f.steps.length - 1 <= depth);
          return { root: id, depth, flows, truncated: opts.flowsCut ?? false };
        }
        case "/api/v1/ws/w1/history":
          return {
            symbol_id: url.searchParams.get("id"),
            walked: opts.git?.walked ?? 0,
            items:
              !opts.git?.walked || opts.git.changes === "none"
                ? []
                : opts.git.changes === "many" || opts.git.changes === "exact"
                  ? Array.from(
                      { length: opts.git.changes === "exact" ? HISTORY_LIMIT : Number(url.searchParams.get("limit")) },
                      (_, i) => ({
                        rev: `r${i}`,
                        time: null,
                        author: null,
                        message: null,
                        change: "modified",
                        symbol_id: "py:app/area.py:total_area",
                        old_symbol_id: null,
                        lines_added: 1,
                        lines_removed: 0,
                      }),
                    )
                  : [
                      {
                        rev: "c3c3c3c3c3c3",
                        time: "2026-12-01T09:00:00+00:00",
                        author: "Ada",
                        message: "Count borders too\n\nLonger body.",
                        change: "modified",
                        symbol_id: "py:app/area.py:total_area",
                        old_symbol_id: null,
                        lines_added: 3,
                        lines_removed: 1,
                      },
                      {
                        rev: "b2b2b2b2b2b2",
                        time: "2026-11-20T09:00:00+00:00",
                        author: null,
                        message: null,
                        change: "renamed",
                        symbol_id: "py:app/area.py:total_area",
                        old_symbol_id: "py:app/area.py:area_sum",
                        lines_added: 1,
                        lines_removed: 1,
                      },
                    ],
          };
        case "/api/v1/ws/w1/tests/history":
          return { test_id: url.searchParams.get("test"), flaky: false, runs: [] };
        case "/api/v1/ws/w1/history/walk":
          if (opts.git && !opts.git.walkFails) opts.git.walked += opts.git.reads ?? 40;
          return { job_id: "h1" };
        case "/api/v1/ws/w1/jobs/h1":
          return opts.git?.walkFails
            ? { id: "h1", type: "history.walk", state: "failed", result: { error: "not a git repository" } }
            : { id: "h1", type: "history.walk", state: "done", result: { commits: opts.git?.reads ?? 40 } };
        case "/api/v1/ws/w1/tests/unreached":
          return { path_prefix: "", files: 0, executable: 0, reached: 0, total: 0, offset: 0, items: [] };
        default:
          return { status: 404 };
      }
    })();
    const status =
      url.pathname.endsWith("/symbol") && opts.symbolStatus
        ? opts.symbolStatus
        : url.pathname.endsWith("/outline") && typeof opts.outline === "number"
          ? opts.outline
          : url.pathname.endsWith("/editor/open") && opts.editorOpen
            ? opts.editorOpen
            : url.pathname.endsWith("/w1/editor") && opts.editorLinks
              ? opts.editorLinks
              : url.pathname.endsWith("/settings/editor") && opts.editorSettings
                ? opts.editorSettings
                : url.pathname.endsWith("/tests/status") && opts.testStatus
                  ? opts.testStatus
                  : url.pathname.endsWith("/flows/trace") && opts.flowsFail
                    ? 500
                    : url.pathname.endsWith("/history") && opts.git?.status
                      ? opts.git.status
                      : url.pathname.endsWith("/symbol/docs") && opts.docs === 500
                        ? 500
                        : 200;
    const problem = status === 422 ? { status, detail: "cannot start 'nano-x': not found" } : { status };
    return new Response(JSON.stringify(status === 200 ? body : problem), {
      status,
      headers: { "content-type": "application/json" },
    });
  }) as unknown as typeof globalThis.fetch;
  render(
    <QueryClientProvider client={opts.client ?? new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App
        api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })}
        history={opts.history ?? createMemoryHistory({ initialEntries: [path] })}
      />
    </QueryClientProvider>,
  );
  return requests;
}

afterEach(cleanup);

describe("explorer", () => {
  it("shows the search filters only while searching, and says what the screen is for", async () => {
    const user = userEvent.setup();
    setup();
    expect(await screen.findByText(/^Type the name of a function or class/)).toBeTruthy();
    expect(screen.queryByText("Narrow the results")).toBeNull();
    expect(screen.queryByRole("button", { name: "method" })).toBeNull();
    await user.type(screen.getByLabelText("Find a function or class"), "area");
    expect(screen.getByRole("group", { name: "Narrow the results" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "method" })).toBeTruthy();
    expect(screen.queryByText(/^Type the name of a function or class/)).toBeNull();
  });

  it("lists the files beside the main pane, not in the screens list, and folds them away", async () => {
    const user = userEvent.setup();
    try {
      setup();
      const files = await screen.findByRole("complementary", { name: "Files" });
      expect(within(files).getByRole("heading", { name: "Files" })).toBeTruthy();
      const tree = await within(files).findByRole("treegrid", { name: "Files" });
      expect(screen.getByRole("navigation", { name: "Screens" }).contains(tree)).toBe(false);
      await user.click(within(files).getByRole("button", { name: "Hide files" }));
      expect(files.classList.contains("cx-pane-collapsed")).toBe(true);
      expect(screen.queryByRole("treegrid", { name: "Files" })).toBeNull();
      expect(localStorage.getItem("codeithax.sideOpen")).toBe("0");
      await user.click(within(files).getByRole("button", { name: "Show files" }));
      expect(within(files).getByRole("treegrid", { name: "Files" })).toBeTruthy();
      expect(localStorage.getItem("codeithax.sideOpen")).toBeNull();
    } finally {
      localStorage.removeItem("codeithax.sideOpen");
    }
  });

  it("opens on the project: its name, what it is, its code and the files to start with, until something is open", async () => {
    const user = userEvent.setup();
    setup("/explorer", { startHere: true });
    expect(await screen.findByRole("heading", { level: 2, name: "shapes" })).toBeTruthy();
    expect(await screen.findByText("Shapes measures shapes.")).toBeTruthy();
    expect(screen.getByText(/^\d+ files?: .*TypeScript/)).toBeTruthy();
    const start = screen.getByRole("region", { name: "Where to start" });
    const steps = within(start).getAllByRole("listitem");
    expect(steps).toHaveLength(6); // the Overview lists the rest
    expect(steps[0]?.textContent).toBe("web/area.ts a program starts here");
    expect(within(start).getByRole("link", { name: "a map of the project" }).getAttribute("href")).toBe("/overview");
    expect(
      within(start)
        .getByRole("link", { name: /follow what it does/ })
        .getAttribute("href"),
    ).toBe("/flows");
    // A file opens its code, a folder what is in it.
    await user.click(within(steps[0] as HTMLElement).getByRole("button", { name: "web/area.ts" }));
    await screen.findByRole("region", { name: "File web/area.ts" });
    expect(screen.queryByRole("region", { name: "Where to start" })).toBeNull();
    expect(screen.queryByRole("heading", { level: 2, name: "shapes" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Back" }));
    const again = await screen.findByRole("region", { name: "Where to start" });
    await user.click(within(again).getByRole("button", { name: "The web part" }));
    await screen.findByRole("region", { name: "Folder web" });
  });

  it("lists and counts what is in a file at every level, a class's methods too, without its module", async () => {
    setup("/explorer?in=web%2Farea.ts", { outline: "module" });
    const file = await screen.findByRole("region", { name: "File web/area.ts" });
    expect(await within(file).findByText(/^TypeScript · 4 functions, classes and other names in it/)).toBeTruthy();
    for (const name of ["Shape", "width", "height", "total_area"])
      expect(within(within(file).getByRole("group")).getByRole("button", { name })).toBeTruthy();
  });

  it("summarises a folder or file picked in the tree, with its files and symbols, until a symbol is picked", async () => {
    const user = userEvent.setup();
    const history = createMemoryHistory({ initialEntries: ["/explorer"] });
    setup("/explorer", { history });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    const row = (name: string) => within(tree).getByText(name).closest('[role="row"]') as HTMLElement;
    await waitFor(() => expect(row("web/")).toBeTruthy());
    await user.click(row("web/"));
    const folder = await screen.findByRole("region", { name: "Folder web" });
    expect(within(folder).getByText("2 files in all: 2 TypeScript")).toBeTruthy();
    // Its own files, each opening the same way.
    await user.click(within(folder).getByRole("button", { name: "area.ts" }));
    const file = await screen.findByRole("region", { name: "File web/area.ts" });
    expect(within(file).getByText(/^TypeScript · 3 functions, classes and other names in it/)).toBeTruthy();
    expect(within(file).getByRole("button", { name: "area" })).toBeTruthy(); // a class's method too
    expect(within(tree).getByText("area.ts").closest('[role="row"]')?.getAttribute("aria-selected")).toBe("true");
    // Show in Overview opens the file's folder there.
    await user.click(within(file).getByRole("button", { name: "Show in Overview" }));
    await waitFor(() => expect(history.location.pathname).toBe("/overview"));
    expect(history.location.search).toContain("path=web");
    history.back();
    // A symbol of the file opens its graph and inspector in place of the summary.
    await user.click(await within(await screen.findByRole("treegrid", { name: "Files" })).findByText("web/"));
    await user.click(
      within(await screen.findByRole("region", { name: "Folder web" })).getByRole("button", { name: "area.ts" }),
    );
    await user.click(
      within(within(await screen.findByRole("region", { name: "File web/area.ts" })).getByRole("group")).getByRole(
        "button",
        { name: "total_area" },
      ),
    );
    await waitFor(() => expect(history.location.search).toContain("symbol="));
    expect(screen.queryByRole("region", { name: /^File / })).toBeNull();
  });

  it("keeps the folder or file picked in the address: Back, a link and another screen's way back show it (NAV-04)", async () => {
    const user = userEvent.setup();
    const history = createMemoryHistory({ initialEntries: ["/explorer"] });
    setup("/explorer", { history });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await user.click(await within(tree).findByText("web/"));
    const folder = await screen.findByRole("region", { name: "Folder web" });
    expect(history.location.search).toBe("?in=web");
    // Picking the folder opens it in Files too.
    expect(await within(tree).findByText("area.ts")).toBeTruthy();
    await user.click(within(folder).getByRole("button", { name: "area.ts" }));
    await screen.findByRole("region", { name: "File web/area.ts" });
    const at = () => screen.getByRole("navigation", { name: "Location" }).textContent;
    expect(at()).toBe("shapes/web/area.ts");
    expect(document.title).toBe("area.ts · Explorer · Code-Ithax");
    await user.click(screen.getByRole("button", { name: "Back" }));
    await screen.findByRole("region", { name: "Folder web" });
    expect(within(tree).getByText("web/").closest('[role="row"]')?.getAttribute("aria-selected")).toBe("true");
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("region", { name: "Where to start" })).toBeTruthy();
    // Its row is not picked any more, so a click opens it again.
    const web = () => within(tree).getByText("web/").closest('[role="row"]') as HTMLElement;
    await waitFor(() => expect(web().getAttribute("aria-selected")).toBe("false"));
    // Nor does another screen lead back to it.
    await user.click(screen.getByRole("link", { name: /^Tests/ }));
    await screen.findByRole("heading", { level: 1, name: "Tests" });
    await user.click(screen.getByRole("link", { name: /^Explorer/ }));
    expect(await screen.findByRole("region", { name: "Where to start" })).toBeTruthy();
    expect(history.location.search).toBe("");
    await user.click(await within(await screen.findByRole("treegrid", { name: "Files" })).findByText("web/"));
    await screen.findByRole("region", { name: "Folder web" });
    cleanup();
    resetFilesPane();
    const link = createMemoryHistory({ initialEntries: ["/explorer?in=web%2Farea.ts"] });
    setup("", { history: link });
    const file = await screen.findByRole("region", { name: "File web/area.ts" });
    // Another screen and back to the bare Explorer: the file is still the one shown.
    await user.click(screen.getByRole("link", { name: /^Tests/ }));
    await screen.findByRole("heading", { level: 1, name: "Tests" });
    await user.click(screen.getByRole("link", { name: /^Explorer/ }));
    await screen.findByRole("region", { name: "File web/area.ts" });
    expect(link.location.search).toBe("?in=web%2Farea.ts");
    expect(file.isConnected).toBe(false);
    cleanup();
    resetFilesPane();
    // With a symbol open, a folder is picked in the tree only: the symbol stays.
    const symbol = "?symbol=py%3Aapp%2Farea.py%3Atotal_area";
    const open = createMemoryHistory({ initialEntries: ["/explorer", `/explorer${symbol}`], initialIndex: 1 });
    setup("", { history: open });
    await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(within(await screen.findByRole("treegrid", { name: "Files" })).getByText("web/"));
    expect(open.location.search).toBe(symbol);
    // Closed again, that folder opens with a click.
    open.back();
    await screen.findByRole("region", { name: "Where to start" });
    await user.click(await within(await screen.findByRole("treegrid", { name: "Files" })).findByText("web/"));
    await screen.findByRole("region", { name: "Folder web" });
  });

  it("says that a file or folder in the address is no longer in the index, and shows no empty folder for it", async () => {
    setup("/explorer?in=web%2Fold.ts");
    const said = await screen.findByText(/is not in the index\. It may have been renamed/);
    expect(said.textContent).toMatch(/^web\/old\.ts is not/);
    expect(screen.queryByRole("region", { name: /^(Folder|File|Where to start|No code)/ })).toBeNull();
    // While the files are being read it may only not be there yet.
    act(() =>
      useLive.setState({ jobs: { i1: { id: "i1", workspace: "w1", type: "index", state: "running" } } } as never),
    );
    onTestFinished(() => useLive.setState({ jobs: {} }));
    expect(await screen.findByText("Reading the files of this folder.")).toBeTruthy();
    expect(screen.queryByText(/is not in the index/)).toBeNull();
    // Files does not open for it either.
    expect(within(await screen.findByRole("treegrid", { name: "Files" })).queryByText("area.ts")).toBeNull();
  });

  it("leaves a folder the person folded alone when the files are read again", async () => {
    const user = userEvent.setup();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    setup("/explorer?in=web%2Farea.ts", { client });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await within(tree).findByText("area.ts"); // opened down to the picked file
    await user.click(within(tree).getByText("web/"));
    await user.keyboard("{ArrowLeft}");
    await waitFor(() => expect(within(tree).queryByText("area.ts")).toBeNull());
    // An index pass: the same files, one of them read again.
    act(() => {
      client.setQueryData(["files", "w1"], (old: FileItem[] | undefined) =>
        old?.map((f) => (f.path === "app/area.py" ? { ...f, status: "stale" as const } : f)),
      );
    });
    expect(await screen.findByRole("region", { name: "Folder web" })).toBeTruthy();
    expect(within(tree).queryByText("area.ts")).toBeNull();
  });

  it("says that a folder holds no code it can read, and what to do, in place of where to start", async () => {
    setup("/explorer", { noCode: true });
    const none = await screen.findByRole("region", { name: "No code found" });
    expect(none.textContent).toContain("reads Python, JavaScript, TypeScript, C and C++ files and Jupyter notebooks");
    expect(within(none).getByRole("link", { name: "Workspaces" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Where to start" })).toBeNull();
    expect(screen.getByText("No code files to show here.")).toBeTruthy();
    // While the files are being read, that is all there is to say.
    act(() =>
      useLive.setState({ jobs: { i1: { id: "i1", workspace: "w1", type: "index", state: "running" } } } as never),
    );
    onTestFinished(() => useLive.setState({ jobs: {} }));
    expect(await screen.findByText("Reading the files of this folder.")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "No code found" })).toBeNull();
  });

  it("drops the picked folder when another workspace opens, though it has the same folder", async () => {
    const user = userEvent.setup();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const workspaces = [{ id: "w1", name: "shapes", root: "/src/shapes" }];
    const requests = setup("/explorer", { client, workspaces });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(within(tree).getByText("web/")).toBeTruthy());
    await user.click(within(tree).getByText("web/").closest('[role="row"]') as HTMLElement);
    await screen.findByRole("region", { name: "Folder web" });
    workspaces.splice(0, 1, { id: "w2", name: "other", root: "/o" });
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    await waitFor(() => expect(requests.some((u) => u.pathname === "/api/v1/ws/w2/files")).toBe(true));
    await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(screen.queryByRole("region", { name: "Folder web" })).toBeNull());
  });

  it("opens a folded inspector when another symbol opens, and leaves it folded until then", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent("py:app/area.py:total_area")}`);
    await user.click(await screen.findByRole("button", { name: "Hide inspector" }));
    expect(screen.getByRole("button", { name: "Show inspector" })).toBeTruthy();
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await user.click(await within(tree).findByText("Shape"));
    expect(await screen.findByRole("button", { name: "Hide inspector" })).toBeTruthy();
  });

  it("opens Files down to the open symbol, the class of a method included", async () => {
    setup(`/explorer?symbol=${encodeURIComponent("py:app/area.py:Shape.area")}`, { notes: "members" });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    const row = (text: string) => within(tree).getByText(text).closest('[role="row"]');
    await waitFor(() => expect(row("Shape")?.getAttribute("aria-expanded")).toBe("true"));
    expect(row("app/")?.getAttribute("aria-expanded")).toBe("true");
    expect(row("area")?.getAttribute("aria-selected")).toBe("true");
  });

  it("searches with kind and language facets and selects a result", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await user.type(await screen.findByLabelText("Find a function or class"), "area");
    await user.click(screen.getByRole("button", { name: "method" }));
    await user.click(screen.getByRole("button", { name: "Python" }));
    await screen.findByRole("listbox", { name: "Search results" });
    await waitFor(() => {
      const last = requests.filter((u) => u.pathname.endsWith("/symbols")).at(-1);
      expect([last?.searchParams.get("q"), last?.searchParams.get("kind"), last?.searchParams.get("lang")]).toEqual([
        "area",
        "method",
        "py",
      ]);
    });
    await waitFor(() => expect(screen.getByTestId("results").getAttribute("aria-busy")).toBe("false"));
    await user.click(within(screen.getByRole("listbox", { name: "Search results" })).getByRole("option"));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByRole("heading", { name: "total_area" })).toBeTruthy();
    const own = await screen.findByRole("region", { name: "Its code" });
    expect((await within(own).findByLabelText(/app\/area\.py, lines 3/)).textContent).toContain("total_area");
  });

  it("shows the symbol's source lines, numbered, and warns when the file is stale", async () => {
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&tab=code", { stale: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const pre = await within(inspector).findByLabelText("app/area.py, lines 3 to 4");
    expect(pre.textContent).toBe("3def total_area(w, h):\n4    return w * h\n");
    expect(within(inspector).getByRole("status").textContent).toMatch(/changed on disk/);
    const src = requests.find((u) => u.pathname.endsWith("/source") && u.searchParams.get("path") === "app/area.py");
    expect([src?.searchParams.get("path"), src?.searchParams.get("start"), src?.searchParams.get("end")]).toEqual([
      "app/area.py",
      "3",
      "9",
    ]);
  });

  it("says a symbol is gone only on 404, and shows a load error otherwise", async () => {
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Agone", { symbolStatus: 404 });
    expect(await screen.findByText(/not in the project any more/)).toBeTruthy();
    cleanup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Abroken", { symbolStatus: 500 });
    // The Function level and the inspector both say so, each in its own words.
    expect(await screen.findByText("Could not load this code. HTTP 500")).toBeTruthy();
    expect(await screen.findByText("Could not load this code. Reload to try again.")).toBeTruthy();
  });

  it("lists edge kinds no group names under Other, with their kind", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { extraEdge: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("tab", { name: "Relations" }));
    const other = within(inspector).getByRole("region", { name: "Other" });
    expect(within(other).getByText(/decorated_by \(out\) · likely/)).toBeTruthy();
  });

  it("loads every page of files, following the server's counts", async () => {
    const requests = setup();
    await waitFor(() =>
      expect(requests.filter((u) => u.pathname.endsWith("/files")).map((u) => u.searchParams.get("offset"))).toEqual([
        "0",
        "500",
      ]),
    );
    expect(await screen.findByText(/^3 files: /)).toBeTruthy();
  });

  it("deep links to a symbol", async () => {
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText("total_area")).toBeTruthy();
    expect(within(inspector).getByText("Area of a rectangle.")).toBeTruthy();
    // The location bar names the symbol, so the screen's heading is kept for screen readers only.
    expect(screen.getByRole("heading", { level: 1, name: "Explorer" }).className).toBe("cx-visually-hidden");
    expect(screen.getByText("3 files indexed").className).toBe("cx-visually-hidden");
  });

  it("heads the inspector with the signature, the summary and a failing-test line that opens Tests", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await within(inspector).findByText("total_area");
    expect(within(inspector).getByText("def total_area(w, h)").className).toBe("cx-symbol-sig");
    // The one-paragraph docstring is the summary, so the Code tab does not repeat it.
    expect(
      within(inspector)
        .getAllByText("Area of a rectangle.")
        .map((p) => p.className),
    ).toEqual(["cx-symbol-summary"]);
    expect(await within(inspector).findByText("1 linked test failed on the last run.")).toBeTruthy();
    await user.click(within(inspector).getByRole("button", { name: "Show tests" }));
    expect(within(inspector).getByRole("tab", { name: "Tests" }).getAttribute("aria-selected")).toBe("true");
    expect(await within(inspector).findByRole("button", { name: /test_total.*Failed/ })).toBeTruthy();
  });

  it("lists the flows that reach a symbol, a chosen number of calls deep, each opening on Flows (ADPT-02)", async () => {
    const user = userEvent.setup();
    const history = createMemoryHistory({ initialEntries: ["/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area"] });
    const requests = setup("", { history });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Flows");
    const panel = await within(inspector).findByRole("region", { name: "Flows through this" });
    const list = within(panel).getByRole("list", { name: "Flows" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(2));
    expect(
      within(list)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["command main 2 steps away", "test test_total 1 call away · run by a test"]);
    const asked = requests.filter((u) => u.pathname.endsWith("/flows/trace")).at(-1);
    expect([asked?.searchParams.get("id"), asked?.searchParams.get("depth")]).toEqual([
      "py:app/area.py:total_area",
      "3",
    ]);
    await user.selectOptions(within(panel).getByRole("combobox", { name: "Calls deep" }), "1");
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(1));
    const toTop = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    onTestFinished(() => toTop.mockRestore());
    await user.click(within(list).getByRole("button", { name: /test_total/ }));
    await waitFor(() => expect(history.location.pathname).toBe("/flows"));
    await waitFor(() => expect(toTop).toHaveBeenCalled()); // another screen: it opens at its top
    expect(new URLSearchParams(history.location.search).get("entry")).toBe("py:tests/test_area.py:test_total");
    // The flow opens at the symbol it was found through, as deep as it was looked for.
    expect(new URLSearchParams(history.location.search).get("step")).toBe("py:app/area.py:total_area");
    expect(new URLSearchParams(history.location.search).get("depth")).toBe("1");
  });

  it("opens a flow along disputed calls with them, or its symbol would not be in it", async () => {
    const user = userEvent.setup();
    const history = createMemoryHistory({
      initialEntries: ["/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file"],
    });
    setup("", { history });
    await user.click(await filter(user, /^How sure/));
    await user.click(screen.getByRole("checkbox", { name: /Show calls that are not confirmed/ }));
    await user.keyboard("{Escape}");
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Flows");
    await user.click(await within(inspector).findByRole("button", { name: /test_total/ }));
    await waitFor(() => expect(history.location.pathname).toBe("/flows"));
    expect(new URLSearchParams(history.location.search).get("disputed")).toBe("true");
  });

  it("says when the flows through a symbol were cut, or cannot be read", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { flowsCut: true });
    let inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Flows");
    expect(await within(inspector).findByText("Not every flow is shown: lower the depth to see fewer.")).toBeTruthy();
    cleanup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { flowsFail: true });
    inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Flows");
    expect(await within(inspector).findByText(/Could not find the flows/)).toBeTruthy();
    expect(within(inspector).queryByText(/Not every flow is shown/)).toBeNull();
  });

  it("opens the impact of a symbol from its inspector (ADPT-03)", async () => {
    const user = userEvent.setup();
    const history = createMemoryHistory({ initialEntries: ["/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area"] });
    setup("", { history });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Impact" }));
    await waitFor(() => expect(history.location.pathname).toBe("/impact"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe("py:app/area.py:total_area");
  });

  it("says when no entry point reaches a symbol", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Aarea");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Flows");
    const panel = await within(inspector).findByRole("region", { name: "Flows through this" });
    expect(
      await within(panel).findByText("No place where the program starts reaches this within 3 calls."),
    ).toBeTruthy();
    await user.selectOptions(within(panel).getByRole("combobox", { name: "Calls deep" }), "1");
    expect(
      await within(panel).findByText("No place where the program starts reaches this within 1 call."),
    ).toBeTruthy();
  });

  it("shows a symbol's history once the git history is read, renames included", async () => {
    const user = userEvent.setup();
    const git = { walked: 0 };
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { git });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "History");
    const panel = await within(inspector).findByRole("region", { name: "History" });
    expect(await within(panel).findByText(/The git history has not been read yet/)).toBeTruthy();
    // Reading it starts a history.walk job; the tab reads the history again when the job ends.
    await user.click(within(panel).getByRole("button", { name: "Read the git history" }));
    expect(await within(panel).findByText("2 changes in the 40 commits read, newest first")).toBeTruthy();
    expect(requests.some((u) => u.pathname.endsWith("/history/walk"))).toBe(true);
    const rows = within(within(panel).getByRole("list", { name: "Changes" })).getAllByRole("listitem");
    expect(rows[0]?.textContent).toContain("Changed");
    expect(rows[0]?.textContent).toContain("2026-12-01 · Ada · c3c3c3c · +3 −1");
    expect(rows[0]?.textContent).toContain("Count borders too");
    expect(rows[0]?.textContent).not.toContain("Longer body.");
    expect(rows[1]?.textContent).toContain("Renamed from app/area.py:area_sum");
    expect(rows[1]?.textContent).toContain("unknown author");
    expect(within(panel).getByRole("button", { name: "Read more of the git history" })).toBeTruthy();
    // While a history walk runs (started here or elsewhere), the button waits for it.
    act(() =>
      useLive.setState((st) => ({ jobs: { ...st.jobs, h9: { id: "h9", workspace: "w1", type: "history.walk" } } })),
    );
    const busy = within(panel).getByRole("button", { name: "Reading the git history" });
    expect(busy.hasAttribute("disabled")).toBe(true);
    act(() => useLive.setState({ jobs: {} }));
  });

  it("says when a symbol has no change in the commits read", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { git: { walked: 40, changes: "none" } });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "History");
    const panel = await within(inspector).findByRole("region", { name: "History" });
    expect(await within(panel).findByText("No change to it in the 40 commits read.")).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "Read more of the git history" })).toBeTruthy();
    expect(within(panel).queryByRole("list", { name: "Changes" })).toBeNull();
  });

  it("says when only the latest changes are shown", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", {
      git: { walked: 900, changes: "many" },
    });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "History");
    expect(
      await within(inspector).findByText(
        `The ${HISTORY_LIMIT} latest changes in the 900 commits read, newest first; older ones are not shown`,
      ),
    ).toBeTruthy();
    expect(
      requests
        .filter((u) => u.pathname.endsWith("/history"))
        .at(-1)
        ?.searchParams.get("limit"),
    ).toBe(String(HISTORY_LIMIT + 1));
    expect(within(inspector).getAllByRole("listitem")).toHaveLength(HISTORY_LIMIT);
  });

  it("shows every change of a symbol with exactly as many as the tab shows, with no note", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { git: { walked: 900, changes: "exact" } });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "History");
    expect(
      await within(inspector).findByText(`${HISTORY_LIMIT} changes in the 900 commits read, newest first`),
    ).toBeTruthy();
  });

  it("says when a read finds no commit: an empty repository, or a history read to its start", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { git: { walked: 0, reads: 0 } });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "History");
    const panel = await within(inspector).findByRole("region", { name: "History" });
    await user.click(await within(panel).findByRole("button", { name: "Read the git history" }));
    expect(await within(panel).findByText("This repository has no commits to read yet.")).toBeTruthy();
    cleanup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { git: { walked: 40, reads: 0, changes: "none" } });
    const again = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, again, "History");
    const tab = await within(again).findByRole("region", { name: "History" });
    expect(within(tab).queryByText(/No commits left to read/)).toBeNull();
    await user.click(await within(tab).findByRole("button", { name: "Read more of the git history" }));
    expect(await within(tab).findByText("No commits left to read: the whole history is read.")).toBeTruthy();
  });

  it("dates a change in the local time zone, not by its UTC day", () => {
    vi.stubEnv("TZ", "Asia/Tokyo");
    try {
      // 20:00 UTC on the 1st is already the 2nd in Tokyo.
      expect(localDate("2026-12-01T20:00:00+00:00")).toBe("2026-12-02");
      vi.stubEnv("TZ", "America/New_York");
      // 03:00 UTC on the 2nd is still the 1st in New York.
      expect(localDate("2026-12-02T03:00:00+00:00")).toBe("2026-12-01");
    } finally {
      vi.unstubAllEnvs();
    }
    expect(localDate("not a time")).toBe("not a time");
  });

  it("says when reading the git history fails", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { git: { walked: 0, walkFails: true } });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "History");
    const panel = await within(inspector).findByRole("region", { name: "History" });
    await user.click(await within(panel).findByRole("button", { name: "Read the git history" }));
    expect((await within(panel).findByRole("alert")).textContent).toBe(
      "The history read failed: not a git repository. See Jobs for its result.",
    );
    expect(within(panel).getByText(/The git history has not been read yet/)).toBeTruthy();
  });

  it("says when the history fails to load", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { git: { walked: 0, status: 500 } });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "History");
    expect(await within(inspector).findByText(/Could not load the history\./)).toBeTruthy();
  });

  it("words history changes", () => {
    const base = {
      rev: "r",
      time: null,
      author: null,
      message: null,
      symbol_id: "py:b.py:g",
      old_symbol_id: null,
      lines_added: 0,
      lines_removed: 0,
    };
    expect(changeWords({ ...base, change: "added" })).toBe("Added");
    expect(changeWords({ ...base, change: "moved", old_symbol_id: "py:a.py:g" })).toBe("Moved from a.py:g");
    expect(changeWords({ ...base, change: "deleted" })).toBe("Deleted");
    expect(changeWords({ ...base, change: "split" })).toBe("split");
  });

  it("deep links to a symbol and lists relations with confidence", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("tab", { name: "Relations" }));
    const calledBy = within(inspector).getByRole("region", { name: "Called by" });
    expect(within(calledBy).getByText("run")).toBeTruthy();
    expect(within(calledBy).getByText(/a guess/)).toBeTruthy();
    expect(within(calledBy).getByText("?")).toBeTruthy();
    // A link that is sure carries no label; only the unsure ones do.
    expect(within(inspector).getByRole("region", { name: "Calls" }).querySelector(".cx-evidence")).toBeNull();
    // A low-confidence edge brings the legend, and each edge says what its confidence means.
    expect(within(inspector).getByText(/\? a guess: only the name matches/)).toBeTruthy();
    // This server does not list index.precise, so the legend does not point to the Jedi check.
    expect(within(inspector).getByText(/\? a guess: only the name matches/).textContent).not.toContain("Jedi");
    expect(
      within(calledBy)
        .getByText(/a guess/)
        .getAttribute("title"),
    ).toBe(
      "A guess: only the name matches, so it may be another one with the same name. Found by reading the code, without running it.",
    );
  });

  it("marks open notes on tree rows, graph nodes and code lines (NOTE-05)", async () => {
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file", { notes: true });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    const row = (name: string) => within(tree).getByText(name).closest('[role="row"]') as HTMLElement;
    // A folder and a file count the open notes on the symbols in them; resolved notes are left out.
    await waitFor(() =>
      expect(within(row("app/")).getByRole("img").getAttribute("aria-label")).toBe("2 open notes, 1 needing review"),
    );
    expect(within(row("web/")).queryByRole("img")).toBeNull();
    // Files is open down to the symbol shown.
    await within(tree).findByText("total_area");
    await within(tree).findByText("total_area");
    expect(within(row("area.py")).getByRole("img").getAttribute("title")).toBe("2 open notes, 1 needing review");
    expect(within(row("total_area")).getByRole("img").textContent).toBe("✎2");
    expect(within(row("Shape")).queryByRole("img")).toBeNull();
    // A graph node says how many open notes its symbol has.
    expect(await screen.findByRole("button", { name: "function run 1 open note in main.py" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "function area in app/area.py" })).toBeTruthy();
    // The code view marks the first line of a symbol with notes.
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const code = await within(inspector).findByRole("figure", { name: /app\/area\.py, lines 3 to 4/ });
    expect(code.querySelector("pre")?.tabIndex).toBe(0); // the arrow keys scroll it
    expect(
      within(code)
        .getAllByRole("img")
        .map((m) => m.getAttribute("aria-label")),
    ).toEqual(["2 open notes, 1 needing review"]);
  });

  it("marks bookmarked symbols on tree rows and graph nodes (ADPT-08)", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file", {
      bookmarks: [
        { id: "b1", anchor_symbol: "py:main.py:run", category: "Docs" },
        { id: "b2", anchor_symbol: "py:app/area.py:total_area", anchor_state: "needs_review" },
      ],
    });
    // A graph node says it is bookmarked, and in which category.
    const run = await screen.findByRole("button", { name: "function run bookmarked as Docs in main.py" });
    expect(within(run).getByRole("img").classList.contains("cx-note-mark-review")).toBe(false);
    // The symbol in focus is read out with its bookmark needing review.
    expect(
      screen.getByRole("button", { name: /total_area bookmarked, needing review in app\/area\.py \(in focus\)$/ }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "function area in app/area.py" })).toBeTruthy();
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    const row = (name: string) => within(tree).getByText(name).closest('[role="row"]') as HTMLElement;
    await user.click(await within(tree).findByText("app/"));
    await user.keyboard("{ArrowRight}");
    await user.click(await within(tree).findByText("area.py"));
    await user.keyboard("{ArrowRight}");
    await within(tree).findByText("total_area");
    const star = within(row("total_area")).getByRole("img");
    expect(star.textContent).toBe("★");
    expect(star.getAttribute("aria-label")).toBe("bookmarked, needing review");
    expect(star.classList.contains("cx-note-mark-review")).toBe(true);
    expect(within(row("Shape")).queryByRole("img")).toBeNull();
  });

  it("marks the code line of a member with notes inside the symbol shown, and its own line", async () => {
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3AShape&tab=code", { notes: "members" });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const code = await within(inspector).findByRole("figure", { name: /app\/area\.py, lines 3 to 4/ });
    await waitFor(() => expect(within(code).getAllByRole("img")).toHaveLength(2));
    const marks = within(code).getAllByRole("img");
    // Line 4 is its method's. Line 3 is Shape's own, where total_area also starts in this outline: one
    // marker adds their counts (Shape 1, total_area 2 with 1 needing review).
    expect(marks.map((m) => m.closest(".cx-source-line")?.querySelector(".cx-source-n")?.textContent)).toEqual([
      "3",
      "4",
    ]);
    await waitFor(() =>
      expect(
        within(code)
          .getAllByRole("img")
          .map((m) => m.getAttribute("aria-label")),
      ).toEqual(["3 open notes, 1 needing review", "1 open note"]),
    );
  });

  it("marks a note on an inner block at the block's first line in the code (ADR-49)", async () => {
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&tab=code", { notes: "block" });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const code = await within(inspector).findByRole("figure", { name: /app\/area\.py, lines 3 to 4/ });
    await waitFor(() =>
      expect(
        within(code)
          .getAllByRole("img")
          .map((m) => [
            m.closest(".cx-source-line")?.querySelector(".cx-source-n")?.textContent,
            m.getAttribute("aria-label"),
          ]),
      ).toEqual([
        ["3", "2 open notes, 1 needing review"],
        ["4", "1 open note"],
      ]),
    );
  });

  it("holds the Style fields while a save is under way", async () => {
    const user = userEvent.setup();
    let open = () => {};
    const styles: NonNullable<Options["styles"]> = {
      gate: new Promise<void>((r) => {
        open = r;
      }),
      held: {},
      writes: [],
    };
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { styles });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Style");
    const form = await within(inspector).findByRole("form", { name: "Label and colour" });
    const label = within(form).getByRole("textbox", { name: "Label" }) as HTMLInputElement;
    await user.type(label, "Slow");
    await user.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(label.matches(":disabled")).toBe(true));
    open();
    await waitFor(() => expect(label.matches(":disabled")).toBe(false));
    expect(label.value).toBe("Slow");
  });

  it("leaves a note in a language the Language filter hides off the folder rows", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { notes: "ts" });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    const row = (name: string) => within(tree).getByText(name).closest('[role="row"]') as HTMLElement;
    // A folder counts every open note under it, also one on a file the tree does not list.
    await waitFor(() =>
      expect(within(row("app/")).getByRole("img").getAttribute("aria-label")).toBe("3 open notes, 1 needing review"),
    );
    await user.click(await filter(user, /^Language/));
    await user.click(screen.getByRole("checkbox", { name: "TypeScript · 2 files" }));
    await user.keyboard("{Escape}");
    await waitFor(() =>
      expect(within(row("app/")).getByRole("img").getAttribute("aria-label")).toBe("2 open notes, 1 needing review"),
    );
  });

  it("leaves notes in a language the tree hides off its folder counts", () => {
    const m = countMarks(
      [
        { anchor_symbol: "py:app/a.py:f", anchor_state: "attached", status: "open" },
        { anchor_symbol: "ts:app/b.ts:g", anchor_state: "attached", status: "open" },
      ],
      ["ts"],
    );
    expect(m.paths.get("app")).toEqual({ open: 1, review: 0 });
    expect(m.paths.has("app/b.ts")).toBe(false);
  });

  it("shows custom labels, colours and tooltips on graph nodes and tree rows, and edits them (ADPT-07)", async () => {
    const user = userEvent.setup();
    const styles: NonNullable<Options["styles"]> = {
      held: {
        "py:main.py:run": { label: "Entry", color: "#aa3300", tooltip: "Starts the app" },
        "py:app/area.py:total_area": { label: "Hot path", color: null, tooltip: null },
      },
      writes: [],
    };
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file", { styles });
    // A graph node: its label read out and shown, its colour as an accent, its tooltip on hover.
    // Named by what it shows, in that order (2.5.3).
    const run = await screen.findByRole("button", { name: "function run Entry in main.py" });
    expect(run.textContent?.trim()).toBe("function run Entry");
    expect(run.getAttribute("title")).toBe("Starts the app");
    expect(run.getAttribute("style")).toContain("rgb(170, 51, 0)");
    expect(run.textContent).toContain("Entry");
    // A tree row.
    const tree = screen.getByRole("treegrid", { name: "Files" });
    // Files is open down to the symbol shown.
    await within(tree).findByText("total_area");
    expect(
      within(
        await within(tree)
          .findByText("total_area")
          .then((n) => n.closest('[role="row"]') as HTMLElement),
      ).getByText("Hot path"),
    ).toBeTruthy();
    // The Style tab edits the selected symbol's style.
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Style");
    const form = await within(inspector).findByRole("form", { name: "Label and colour" });
    const label = within(form).getByRole("textbox", { name: "Label" });
    expect((label as HTMLInputElement).value).toBe("Hot path");
    expect((within(form).getByRole("checkbox", { name: "Colour" }) as HTMLInputElement).checked).toBe(false);
    await user.clear(label);
    await user.type(label, "Area sum");
    await user.click(within(form).getByRole("checkbox", { name: "Colour" }));
    await user.type(within(form).getByRole("textbox", { name: "Tooltip" }), "Sums the areas");
    await user.click(within(form).getByRole("button", { name: "Save" }));
    expect((await within(form).findByRole("status")).textContent).toBe("Saved.");
    expect(styles.writes.at(-1)).toEqual({
      method: "PUT",
      id: "py:app/area.py:total_area",
      body: { label: "Area sum", color: "#2e5aac", tooltip: "Sums the areas" },
    });
    // The new label shows by the symbol's name once the styles are read again.
    expect(await within(inspector).findByText("Area sum")).toBeTruthy();
    await user.click(within(form).getByRole("button", { name: "Remove style" }));
    expect((await within(form).findByRole("status")).textContent).toBe("Style removed.");
    expect(styles.writes.at(-1)).toEqual({ method: "DELETE", id: "py:app/area.py:total_area" });
    expect((label as HTMLInputElement).value).toBe("");
    await waitFor(() => expect(within(inspector).queryByText("Area sum")).toBeNull());
  });

  it("bookmarks the selected symbol without leaving it, then leads to the bookmark (ADPT-08)", async () => {
    const user = userEvent.setup();
    const history = createMemoryHistory({ initialEntries: ["/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area"] });
    const bookmarks: NonNullable<Options["bookmarks"]> = [];
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    setup("", { bookmarks, history, client });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "☆ Bookmark" }));
    // The reader stays where they are: the button now says it is bookmarked, keeps the focus, and leads there.
    const marked = await within(inspector).findByRole("button", { name: "Bookmarked: open in Bookmarks" });
    expect(bookmarks).toEqual([{ id: "b1", anchor_symbol: "py:app/area.py:total_area" }]);
    expect(aloud()).toBe("Bookmark added");
    expect(history.location.pathname).toBe("/explorer");
    expect(document.activeElement).toBe(marked);
    // Deleted elsewhere: the button adds one again.
    bookmarks.splice(0);
    await client.invalidateQueries({ queryKey: ["bookmarks"] });
    await user.click(await within(inspector).findByRole("button", { name: "☆ Bookmark" }));
    await user.click(await within(inspector).findByRole("button", { name: "Bookmarked: open in Bookmarks" }));
    expect(bookmarks).toHaveLength(1);
    await waitFor(() => expect(history.location.search).toContain("mark=b1"));
  });

  it("keeps the Style form in step with a change from elsewhere, and says when removing fails", async () => {
    const user = userEvent.setup();
    const styles: NonNullable<Options["styles"]> = {
      held: { "py:app/area.py:total_area": { label: "Old", color: null, tooltip: null } },
      writes: [],
    };
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file", { styles, styleDeleteFails: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Style");
    const form = await within(inspector).findByRole("form", { name: "Label and colour" });
    const label = within(form).getByRole("textbox", { name: "Label" }) as HTMLInputElement;
    expect(label.value).toBe("Old");
    // Another client changes the style; the untouched form follows it once the styles are read again.
    styles.held["py:app/area.py:total_area"] = { label: "New", color: "#112233", tooltip: "From elsewhere" };
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await waitFor(() => expect(label.value).toBe("New"));
    expect((within(form).getByRole("checkbox", { name: "Colour" }) as HTMLInputElement).checked).toBe(true);
    // Once the user types, a change from elsewhere leaves their edits alone, and Save sends them.
    await user.clear(label);
    await user.type(label, "Mine");
    styles.held["py:app/area.py:total_area"] = { label: "Theirs", color: null, tooltip: null };
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "function total_area Theirs in app/area.py (in focus)" })).toBeTruthy(),
    );
    expect(label.value).toBe("Mine");
    focusManager.setFocused(undefined);
    await user.click(within(form).getByRole("button", { name: "Save" }));
    expect((await within(form).findByRole("status")).textContent).toBe("Saved.");
    expect(styles.writes.at(-1)?.body).toEqual({ label: "Mine", color: "#112233", tooltip: "From elsewhere" });
    // Saved values stay in the form, never the ones from before the save.
    expect(label.value).toBe("Mine");
    await user.click(within(form).getByRole("button", { name: "Remove style" }));
    expect((await within(form).findByRole("alert")).textContent).toMatch(/Could not change the style\. disk full/);
    expect(label.value).toBe("Mine");
  });

  it("shows the file tree in the rail", async () => {
    setup();
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    expect(within(tree).getByText("app/")).toBeTruthy();
    expect(within(tree).getByText("web/")).toBeTruthy();
  });

  it("loads a file's symbols only when it opens, nests members, and selects a symbol", async () => {
    const user = userEvent.setup();
    const requests = setup();
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    const row = (name: string) => within(tree).getByText(name).closest('[role="row"]') as HTMLElement;
    await user.click(row("app/")); // selecting a folder row does not navigate
    await user.keyboard("{ArrowRight}");
    expect(requests.some((u) => u.pathname.endsWith("/outline"))).toBe(false);
    await user.click(await within(tree).findByText("area.py"));
    await user.keyboard("{ArrowRight}");
    await waitFor(() =>
      expect(requests.find((u) => u.pathname.endsWith("/outline"))?.searchParams.get("path")).toBe("app/area.py"),
    );
    await user.click(await within(tree).findByText("Shape"));
    await user.keyboard("{ArrowRight}");
    expect(await within(tree).findByText("area")).toBeTruthy(); // the method, nested under its class
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/symbol"))
          .at(-1)
          ?.searchParams.get("id"),
      ).toBe("py:app/area.py:Shape"),
    );
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText("Shape")).toBeTruthy();
  });
});

describe("code navigation", () => {
  it("goes to the definition of a clicked name", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area");
    const own = await screen.findByRole("region", { name: "Its code" }); // the code in the middle, open first
    const code = await within(own).findByLabelText(/app\/area\.py, lines 3/);
    await user.click(within(code).getAllByText("w")[1] as HTMLElement); // "return w * h", line 4
    await waitFor(() => {
      const d = requests.find((u) => u.pathname.endsWith("/definition"));
      expect([d?.searchParams.get("line"), d?.searchParams.get("column")]).toEqual(["4", "12"]);
    });
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/symbol"))
          .at(-1)
          ?.searchParams.get("id"),
      ).toBe("py:app/area.py:area"),
    );
  });

  it("explains a name from a library instead of navigating", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&tab=code", {
      definition: { name: "math", symbol: null, how: "external" },
    });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const code = await within(inspector).findByLabelText(/app\/area\.py, lines 3/);
    // A keyword is coloured, not a link; the names beside it are.
    expect(within(code).getByText("return").className).toBe("cx-syn-kw");
    const names = within(code).getAllByRole("button", { name: "w", hidden: true });
    await user.click(names[names.length - 1] as HTMLElement);
    expect(await within(inspector).findByText("math is from a library.")).toBeTruthy();
  });

  it("says a name is defined here when it is the symbol itself", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&tab=code", {
      definition: { name: "total_area", match: "definition", symbol: { ...sym("total_area") } },
    });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const code = await within(inspector).findByLabelText(/app\/area\.py, lines 3/);
    await user.click(within(code).getByText("total_area"));
    expect(await within(inspector).findByText("total_area is defined here.")).toBeTruthy();
  });

  it("says a recursive call refers to this symbol, not that it is unresolved", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&tab=code", {
      definition: { name: "total_area", match: "reference", symbol: { ...sym("total_area") } },
    });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const code = await within(inspector).findByLabelText(/app\/area\.py, lines 3/);
    await user.click(within(code).getByText("total_area"));
    expect(await within(inspector).findByText("total_area calls itself.")).toBeTruthy();
  });

  it("does not make digits inside numbers clickable", () => {
    expect([..."x = 0x1f + 1e10 + café_ok".matchAll(IDENT)].map((m) => m[0])).toEqual(["x", "café_ok"]);
  });

  it("lists references grouped by kind, page by page", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "References");
    expect(await within(inspector).findByText("3 uses")).toBeTruthy();
    expect(within(within(inspector).getByRole("region", { name: "Calls" })).getByText("run")).toBeTruthy();
    expect(within(inspector).getByRole("region", { name: "Reads" }).querySelector(".cx-evidence")).toBeNull();
    await user.click(within(inspector).getByRole("button", { name: "Show more of 3" }));
    const writes = await within(inspector).findByRole("region", { name: "Writes" });
    expect(within(writes).getByText("setup")).toBeTruthy();
  });
});

describe("call tree", () => {
  it("shows callers as a tree, and sends direction, depth and confidence", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Call tree");
    const report = await within(inspector).findByText("report");
    // main calls report, so it sits in report's nested list
    expect(within(report.closest("li") as HTMLElement).getByText("main")).toBeTruthy();
    expect(within(inspector).getByText("a guess", { exact: false, selector: ".cx-evidence" })).toBeTruthy();
    expect(within(inspector).getByText(/cut off here/)).toBeTruthy();
    await user.selectOptions(within(inspector).getByLabelText("Depth"), "4");
    // The confidence floor comes from the filter bar, shared with the graph and the other lists.
    await user.click(await filter(user, /^How sure/));
    await user.click(screen.getByRole("radio", { name: "Sure only" }));
    await user.keyboard("{Escape}");
    await user.click(within(inspector).getByRole("radio", { name: "Callees" }));
    await waitFor(() => {
      const last = requests.filter((u) => u.pathname.endsWith("/symbol/calls")).at(-1);
      expect([
        last?.searchParams.get("dir"),
        last?.searchParams.get("depth"),
        last?.searchParams.get("min_confidence"),
      ]).toEqual(["out", "4", "high"]);
    });
    expect(await within(inspector).findByText(/calls nothing in the project, among the sure links/)).toBeTruthy();
  });

  it("says when the Edges filter hides calls, and asks the server nothing", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await filter(user, /^Edges/));
    await user.click(screen.getByRole("checkbox", { name: /Calls/ }));
    await user.keyboard("{Escape}");
    await openTab(user, inspector, "Call tree");
    expect(within(inspector).getByText(/The Edges filter hides calls/)).toBeTruthy();
    expect(requests.some((u) => u.pathname.endsWith("/symbol/calls"))).toBe(false);
  });
});

describe("filter bar over the inspector lists", () => {
  it("narrows relations by confidence and kind, and says so when nothing is left", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("tab", { name: "Relations" }));
    expect(within(inspector).getByRole("region", { name: "Called by" })).toBeTruthy();
    await user.click(await filter(user, /^How sure/));
    await user.click(screen.getByRole("radio", { name: "Sure only" }));
    await user.keyboard("{Escape}");
    // run calls total_area with low confidence: it leaves; the high call out stays.
    expect(within(inspector).queryByRole("region", { name: "Called by" })).toBeNull();
    expect(within(inspector).getByRole("region", { name: "Calls" })).toBeTruthy();
    await user.click(await filter(user, /^Edges/));
    for (const name of ["Calls", "Reads", "Writes", "References", "Tests", "Inherits"])
      await user.click(screen.getByRole("checkbox", { name: new RegExp(name) }));
    // The last kind cannot be unchecked: a graph of nothing is not a filter.
    await user.click(screen.getByRole("checkbox", { name: /Imports/ }));
    expect((screen.getByRole("checkbox", { name: /Imports/ }) as HTMLInputElement).checked).toBe(true);
    await user.keyboard("{Escape}");
    expect(within(inspector).getByText(/No relations match these filters/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(within(inspector).getByRole("region", { name: "Called by" })).toBeTruthy();
  });

  it("sends the kinds and the confidence floor for references, and says when no use is left", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "References");
    expect(await within(inspector).findByText("3 uses")).toBeTruthy();
    const lastRefs = () => requests.filter((u) => u.pathname.endsWith("/references")).at(-1);
    await user.click(await filter(user, /^Edges/));
    await user.click(screen.getByRole("checkbox", { name: /Reads/ }));
    await user.keyboard("{Escape}");
    // The server pages by kind, so the count and the pages hold only the kinds still picked.
    expect(await within(inspector).findByText("2 uses")).toBeTruthy();
    expect(within(inspector).queryByRole("region", { name: "Reads" })).toBeNull();
    expect(within(inspector).getByRole("region", { name: "Writes" })).toBeTruthy();
    expect(lastRefs()?.searchParams.get("kinds")).toBe(
      "calls,writes,references,tests,covers,inherits,overrides,imports",
    );
    await user.click(await filter(user, /^How sure/));
    await user.click(screen.getByRole("radio", { name: "Sure or likely" }));
    await waitFor(() => expect(lastRefs()?.searchParams.get("min_confidence")).toBe("medium"));
    await user.keyboard("{Escape}");
    // Leave only Imports: no use is of that kind, so the tab says the filters left nothing.
    await user.click(await filter(user, /^Edges/));
    for (const name of ["Calls", "Writes", "References", "Tests", "Inherits"])
      await user.click(screen.getByRole("checkbox", { name: new RegExp(name) }));
    await user.keyboard("{Escape}");
    expect(await within(inspector).findByText(/No uses match these filters/)).toBeTruthy();
  });
});

describe("filter bar: symbols and language over the inspector lists", () => {
  it("narrows relations, references and the call tree by the other symbol's kind and language", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("tab", { name: "Relations" }));
    expect(within(inspector).getByRole("region", { name: "Calls" })).toBeTruthy();
    await user.click(await filter(user, /^Kinds/));
    await user.click(screen.getByRole("checkbox", { name: "Methods" }));
    await user.keyboard("{Escape}");
    // area is a method: the call out to it leaves; run, a function, still calls in.
    expect(within(inspector).queryByRole("region", { name: "Calls" })).toBeNull();
    expect(within(inspector).getByRole("region", { name: "Called by" })).toBeTruthy();
    // References asks the server for the kinds still shown, so it pages on them.
    await openTab(user, inspector, "References");
    const lastRefs = () => requests.filter((u) => u.pathname.endsWith("/references")).at(-1);
    await waitFor(() => expect(lastRefs()?.searchParams.get("symbol_kinds")).toBeTruthy());
    expect(lastRefs()?.searchParams.get("symbol_kinds")?.split(",")).not.toContain("method");
    expect(lastRefs()?.searchParams.get("symbol_kinds")?.split(",")).toContain("module");
    expect(lastRefs()?.searchParams.get("langs")).toBeNull();
    // The call tree drops report (a method) and main, which reaches the symbol only through it, and
    // says so; cli stays. The legend explains only the lines left: main's low call is gone.
    await openTab(user, inspector, "Call tree");
    expect(await within(inspector).findByText("cli")).toBeTruthy();
    expect(within(inspector).queryByText("report")).toBeNull();
    expect(within(inspector).getByText("2 calls are hidden by the Kinds, Language or Tests filter.")).toBeTruthy();
    expect(within(inspector).queryByText(/a guess/)).toBeNull();
    await user.click(await filter(user, /^Kinds/));
    await user.click(screen.getByRole("checkbox", { name: "Functions" }));
    await user.keyboard("{Escape}");
    expect(await within(inspector).findByText(/No calls match these filters/)).toBeTruthy();
    // Language: hiding py sends the languages left, and empties Relations.
    await user.click(await filter(user, /^Language/));
    await user.click(screen.getByRole("checkbox", { name: "Python · 1 file" }));
    await user.keyboard("{Escape}");
    await openTab(user, inspector, "References");
    await waitFor(() => expect(lastRefs()?.searchParams.get("langs")).toBe("ts"));
    await user.click(within(inspector).getByRole("tab", { name: "Relations" }));
    expect(within(inspector).getByText(/No relations match these filters/)).toBeTruthy();
    // The line that slides (ADR-98) is under the picked tab, and under no other.
    const lined = () =>
      [...inspector.querySelectorAll(".cx-tab-line")].map((el) => el.closest("[role=tab]")?.textContent);
    expect(lined()).toEqual(["Relations"]);
    await user.click(within(inspector).getByRole("tab", { name: "Code" }));
    await waitFor(() => expect(lined()).toEqual(["Code"]));
  });
});

describe("filter bar: symbols, language and the F key", () => {
  it("hides symbols by the state of their tests, and the inspector lists a symbol's tests", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    expect(within(graph).getByRole("button", { name: /test_total/ })).toBeTruthy();
    // Nothing asks for test states until the Tests filter is on.
    expect(requests.some((u) => u.pathname.endsWith("/tests/status"))).toBe(false);
    await user.click(await filter(user, /^Tests/));
    for (const state of ["Passing", "Not run", "Untested"])
      await user.click(screen.getByRole("checkbox", { name: state }));
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: /Tests · 1 of 4/ })).toBeTruthy();
    // run is failing and stays; area passes and test_total has no tests, so both go.
    await waitFor(() =>
      expect(screen.getByText("2 linked names are hidden by the Kinds, Language or Tests filter.")).toBeTruthy(),
    );
    const shown = within(screen.getByRole("figure", { name: /Focus graph/ }));
    expect(shown.getByRole("button", { name: /run in main.py/ })).toBeTruthy();
    expect(shown.queryByRole("button", { name: /test_total/ })).toBeNull();
    // References ask the server for uses by symbols in the picked test states.
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "References");
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/references"))
          .at(-1)
          ?.searchParams.get("test_states"),
      ).toBe("failing"),
    );
    // The Tests tab lists the linked test with its result and link confidence, and opens it on Tests.
    await user.click(within(inspector).getByRole("tab", { name: "Tests" }));
    const row = await within(inspector).findByRole("button", { name: /test_total.*Failed/ });
    await user.click(row);
    expect(await screen.findByRole("heading", { level: 1, name: "Tests" })).toBeTruthy();
    const testInspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(testInspector).findByText("assert 1 == 2")).toBeTruthy();
  });

  it("keeps the bar behind Filters for the next symbol when F is pressed with none open", async () => {
    const user = userEvent.setup();
    const first = "/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file";
    const history = createMemoryHistory({ initialEntries: [first] });
    setup(first, { history });
    await screen.findByRole("figure", { name: /Focus graph/ });
    await user.click(await filter(user, /^Kinds/));
    await user.click(screen.getByRole("checkbox", { name: "Tests" }));
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: /^Filters · 1 on/ })); // hide the bar
    // With no symbol open the bar shows while the filter is on; F moves to it and changes nothing else.
    act(() => history.push("/explorer"));
    await screen.findByRole("toolbar", { name: "Filters" });
    (document.activeElement as HTMLElement | null)?.blur();
    await user.keyboard("f");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Edges/ }));
    act(() => history.push(first));
    await screen.findByRole("figure", { name: /Focus graph/ });
    expect(screen.queryByRole("toolbar", { name: "Filters" })).toBeNull();
    expect(screen.getByRole("button", { name: /^Filters · 1 on/ }).getAttribute("aria-pressed")).toBe("false");
  });

  it("says when the test states fail to load, since the Tests filter then hides nothing", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file", { testStatus: 500 });
    await screen.findByRole("figure", { name: /Focus graph/ });
    await user.click(await filter(user, /^Tests/));
    await user.click(screen.getByRole("checkbox", { name: "Passing" }));
    await user.keyboard("{Escape}");
    expect((await screen.findByRole("alert")).textContent).toMatch(/Could not load the test states/);
  });

  it("hides symbols by kind and by language in the graph, says how many, and F moves to the bar", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    expect(within(graph).getByRole("button", { name: /test_total/ })).toBeTruthy();
    // The bar hides behind the toolbar's Filters button; F, typed outside a field, opens it and focuses
    // the first filter.
    expect(screen.queryByRole("toolbar", { name: "Filters" })).toBeNull();
    (document.activeElement as HTMLElement | null)?.blur();
    await user.keyboard("f");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Edges/ }));
    // The bar is a toolbar: arrow keys move from one filter to the next and back.
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^How sure/ }));
    await user.keyboard("{ArrowLeft}");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Edges/ }));
    await user.click(await filter(user, /^Kinds/));
    await user.click(screen.getByRole("checkbox", { name: "Tests" }));
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: /Kinds · 6 of 7/ })).toBeTruthy();
    expect(
      within(screen.getByRole("figure", { name: /Focus graph/ })).queryByRole("button", { name: /test_total/ }),
    ).toBeNull();
    expect(screen.getByText("1 linked name is hidden by the Kinds, Language or Tests filter.")).toBeTruthy();
    // Language lists only the languages present, with file counts; hiding py leaves only the focus.
    await user.click(await filter(user, /^Language/));
    expect(screen.getByRole("checkbox", { name: "TypeScript · 2 files" })).toBeTruthy();
    await user.click(screen.getByRole("checkbox", { name: "Python · 1 file" }));
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: /Language · 1 of 2/ })).toBeTruthy();
    // The toolbar's Filters button hides the bar and still says how many filters are on.
    const toggle = screen.getByRole("button", { name: /^Filters · 2 on/ });
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    await user.click(toggle);
    expect(screen.queryByRole("toolbar", { name: "Filters" })).toBeNull();
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    await user.click(toggle);
    expect(screen.getByText(/No links match these filters/)).toBeTruthy();
    // The file tree hides the py file and its now empty folder, and says how many files it hid.
    const tree = screen.getByRole("treegrid", { name: "Files" });
    expect(
      screen.getByText("1 file is hidden by the Language filter. The selected one is among them; it stays in focus."),
    ).toBeTruthy();
    expect(within(tree).queryByText("app/")).toBeNull();
    expect(within(tree).getByText("web/")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findByRole("figure", { name: /Focus graph/ })).toBeTruthy();
  });
});

describe("focus graph", () => {
  it("folds a file box to its header and opens it again; the focus's own box does not fold", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    expect(within(graph).getByRole("button", { name: /run in main.py/ })).toBeTruthy();
    expect(within(graph).queryByRole("button", { name: /Collapse app\/area.py \(1 name\)/ })).toBeTruthy();
    const fold = within(graph).getByRole("button", { name: "Collapse main.py (1 name)" });
    expect(fold.getAttribute("aria-expanded")).toBe("true");
    await user.click(fold);
    expect(within(graph).queryByRole("button", { name: /run in main.py/ })).toBeNull();
    const open = within(graph).getByRole("button", { name: "Expand main.py (1 name)" });
    expect(open.getAttribute("aria-expanded")).toBe("false");
    await user.click(open);
    expect(within(graph).getByRole("button", { name: /run in main.py/ })).toBeTruthy();
  });

  it("merges the lines of a folded box with the weakest confidence in words, and the legend follows the lines", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file", { foldCase: true, precise: true });
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    // The server sends cli -> run third; the lines of the symbol in focus are drawn after it, over it.
    const titles = [...graph.querySelectorAll("path[data-kind] title")].map((t) => t.textContent ?? "");
    expect(titles.map((t) => t.includes("total_area"))).toEqual([false, true, true, true]);
    expect(await screen.findByText(/To confirm Python calls, run the check/)).toBeTruthy();
    const legend = /^: only the name matches|\? a guess: only the name matches/;
    // cli -> run is the only low link, so it brings the legend while main.py is open.
    expect(screen.getByText(legend)).toBeTruthy();
    await user.click(within(graph).getByRole("button", { name: "Collapse main.py (2 names)" }));
    expect(within(graph).getByText("2 calls links between a folded box and total_area")).toBeTruthy();
    // The low link is inside the folded box, so it is not drawn and the legend goes with it.
    expect(screen.queryByText(legend)).toBeNull();
    // The table still lists every link, so the legend comes back there.
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    expect(screen.getByText(legend)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Show as graph" }));
    expect(screen.queryByText(legend)).toBeNull();
    const redrawn = screen.getByRole("figure", { name: /Focus graph/ }); // the table view replaced the figure
    await user.click(within(redrawn).getByRole("button", { name: "Expand main.py (2 names)" }));
    expect(screen.getByText(legend)).toBeTruthy();
  });

  it("draws a class's members in a box under its name, which folds to its name", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file", { classCase: true });
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    expect(within(graph).getAllByText("Cli").length).toBeGreaterThan(0); // the class box's name
    expect(within(graph).getByRole("button", { name: "method start in main.py" })).toBeTruthy();
    const fold = within(graph).getByRole("button", { name: "Collapse Cli in main.py (2 names)" });
    expect(fold.getAttribute("aria-expanded")).toBe("true");
    await user.click(fold);
    expect(within(graph).queryByRole("button", { name: "method start in main.py" })).toBeNull();
    expect(within(graph).getByRole("button", { name: /run in main.py/ })).toBeTruthy(); // top level stays
    expect(within(graph).getByText(/Cli · 2$/)).toBeTruthy();
    expect(
      within(graph).getByText("2 calls links between a folded box and total_area · the least sure: likely"),
    ).toBeTruthy();
    // Folding the file hides the class box with it.
    await user.click(within(graph).getByRole("button", { name: "Collapse main.py (3 names)" }));
    expect(within(graph).queryByText(/Cli · 2$/)).toBeNull();
    await user.click(within(graph).getByRole("button", { name: "Expand main.py (3 names)" }));
    await user.click(within(graph).getByRole("button", { name: "Expand Cli in main.py (2 names)" }));
    expect(within(graph).getByRole("button", { name: "method stop in main.py" })).toBeTruthy();
  });

  it("opens in the view a ?view= link asks for, until the person picks another", async () => {
    const user = userEvent.setup();
    const at = "/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file";
    const history = createMemoryHistory({ initialEntries: [`${at}&view=split`] });
    setup(`${at}&view=split`, { history });
    expect(await screen.findByRole("figure", { name: /Focus graph/ })).toBeTruthy();
    expect(await screen.findByRole("region", { name: "Where it is used" })).toBeTruthy();
    expect(screen.getByRole("radio", { name: "Split" }).getAttribute("aria-checked")).toBe("true");
    await user.click(screen.getByRole("radio", { name: "Graph" }));
    expect(screen.queryByRole("region", { name: "Where it is used" })).toBeNull();
    // A link without ?view= (a card click, say) keeps the person's choice...
    act(() => history.push(`${at}`));
    await waitFor(() => expect(history.location.search).not.toContain("view"));
    expect(screen.getByRole("radio", { name: "Graph" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.queryByRole("region", { name: "Where it is used" })).toBeNull();
    // ...and a later link asking for Split (the editor panel's Show in graph) applies it again.
    act(() => history.push(`${at}&view=split`));
    expect(await screen.findByRole("region", { name: "Where it is used" })).toBeTruthy();
    expect(screen.getByRole("radio", { name: "Split" }).getAttribute("aria-checked")).toBe("true");
  });

  it("folds the inspector in Split until it or a tab is asked for, and keeps the other views' fold", async () => {
    const user = userEvent.setup();
    const at = "/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area";
    const history = createMemoryHistory({ initialEntries: [at] });
    setup(at, { history });
    const toggle = (words: string) => screen.findByRole("button", { name: words });
    await toggle("Hide inspector");
    await user.click(screen.getByRole("radio", { name: "Split" }));
    await user.click(await toggle("Show inspector"));
    await toggle("Hide inspector");
    // Folded again for Split, and open as before in Graph.
    await user.click(screen.getByRole("radio", { name: "Graph" }));
    await toggle("Hide inspector");
    await user.click(screen.getByRole("radio", { name: "Split" }));
    await toggle("Show inspector");
    // Another symbol does not open it; a link to a tab does.
    act(() => history.push("/explorer?symbol=py%3Amain.py%3Asetup"));
    await waitFor(() => expect(document.title).toContain("setup"));
    await toggle("Show inspector");
    act(() => history.push("/explorer?symbol=py%3Amain.py%3Asetup&tab=tests"));
    await toggle("Hide inspector");
    cleanup();
    setup(`${at}&view=split&tab=run`);
    await toggle("Hide inspector");
  });

  it("opens the inspector for a tab link that also starts Split's fold", async () => {
    const user = userEvent.setup();
    const at = "/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area";
    // The editor panel waits in Split with no symbol open, then a command asks for a symbol's tab.
    const history = createMemoryHistory({ initialEntries: ["/explorer?view=split"] });
    setup("", { history });
    await screen.findByRole("heading", { level: 1, name: "Explorer" });
    act(() => history.push(`${at}&tab=tests`));
    expect(await screen.findByRole("button", { name: "Hide inspector" })).toBeTruthy();
    // Back in Graph and to Split again by hand, the same tab in the URL asks for nothing new.
    await user.click(screen.getByRole("radio", { name: "Graph" }));
    await user.click(screen.getByRole("radio", { name: "Split" }));
    expect(await screen.findByRole("button", { name: "Show inspector" })).toBeTruthy();
    // From Graph, one link that asks for Split and another tab.
    await user.click(screen.getByRole("radio", { name: "Graph" }));
    act(() => history.push(`${at}&view=split&tab=history`));
    await waitFor(() => expect(screen.getByRole("radio", { name: "Split" }).getAttribute("aria-checked")).toBe("true"));
    expect(screen.getByRole("button", { name: "Hide inspector" })).toBeTruthy();
  });

  it("shows each use as code in Split and Code views, loads more on request, and hides it in Graph", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    await screen.findByRole("figure", { name: /Focus graph/ });
    // The Graph view shows no code; Split shows the code of each use beside the graph.
    expect(screen.queryByRole("region", { name: "Where it is used" })).toBeNull();
    await user.click(screen.getByRole("radio", { name: "Split" }));
    const code = await screen.findByRole("region", { name: "Where it is used" });
    // Above the uses, the symbol's own code: its linked test measured no coverage, so no line is marked.
    const own = screen.getByRole("region", { name: "Its code" });
    expect(await within(own).findByText("No linked test has measured coverage yet.")).toBeTruthy();
    expect(screen.getByRole("figure", { name: /Focus graph/ })).toBeTruthy();
    // Uses on lines 4 and 9 of main.py are two lines apart at the edges, so they share one snippet.
    const fig = await within(code).findByRole("figure", { name: "main.py, lines 4, 9" });
    expect(within(code).getByText("2 of 3 uses loaded")).toBeTruthy();
    const src = requests.filter((u) => u.pathname.endsWith("/source") && u.searchParams.get("path") === "main.py");
    expect([src.at(-1)?.searchParams.get("start"), src.at(-1)?.searchParams.get("end")]).toEqual(["2", "11"]);
    // The mock serves lines 3 and 4: line 4 holds a use, so it is marked.
    await waitFor(() => expect(fig.querySelector("mark")?.textContent).toBe("    return w * h"));
    expect(within(fig).getByRole("button", { name: /calls in run :4/ })).toBeTruthy();
    // The code scrolls sideways in its own box, so it takes focus and the keys scroll it (2.1.1).
    expect(fig.querySelector("pre")?.tabIndex).toBe(0);
    await user.click(within(code).getByRole("button", { name: "Show more code" }));
    expect(await within(code).findByRole("figure", { name: "main.py, lines 2, 4, 9" })).toBeTruthy();
    expect(within(code).getByText("3 uses")).toBeTruthy();
    expect(within(code).queryByRole("button", { name: "Show more code" })).toBeNull();
    // Clicking the user of a use focuses it.
    await user.click(within(code).getByRole("button", { name: /writes in setup :2/ }));
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/references"))
          .at(-1)
          ?.searchParams.get("id"),
      ).toBe("py:main.py:setup"),
    );
    // Code shows the code alone, with no zoom control; Graph hides it again.
    await user.click(screen.getByRole("radio", { name: "Code" }));
    expect(await screen.findByRole("region", { name: "Where it is used" })).toBeTruthy();
    expect(screen.queryByRole("figure", { name: /Focus graph/ })).toBeNull();
    expect(screen.queryByRole("radiogroup", { name: "Zoom level" })).toBeNull();
    await user.click(screen.getByRole("radio", { name: "Graph" }));
    expect(screen.queryByRole("region", { name: "Where it is used" })).toBeNull();
    expect(await screen.findByRole("figure", { name: /Focus graph/ })).toBeTruthy();
  });

  it("shows disputed calls dashed, and says so, only when asked and while low confidence is shown", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    const asked = (path: string) => requests.filter((u) => u.pathname.endsWith(path));
    expect(asked("/graph/focus").every((u) => !u.searchParams.has("include_disputed"))).toBe(true);
    expect(within(graph).queryByRole("button", { name: /guess in main.py/ })).toBeNull();
    await user.click(await filter(user, /^How sure/));
    await user.click(screen.getByRole("checkbox", { name: /Show calls that are not confirmed/ }));
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: /^How sure · with not confirmed/ })).toBeTruthy();
    // With the bar hidden, the toolbar's Filters button still says disputed calls are shown.
    await user.click(screen.getByRole("button", { name: /^Filters · with not confirmed/ }));
    expect(screen.queryByRole("toolbar", { name: "Filters" })).toBeNull();
    await user.click(screen.getByRole("button", { name: /^Filters · with not confirmed/ }));
    const shown = await screen.findByRole("figure", { name: /Focus graph/ });
    await within(shown).findByRole("button", { name: /guess in main.py/ });
    const title = within(shown).getByText("guess calls total_area at line 9 · a guess · not confirmed");
    expect(title.closest("path")?.getAttribute("class")).toContain("cx-fedge-disputed");
    expect(asked("/graph/focus").at(-1)?.searchParams.get("include_disputed")).toBe("true");
    expect(asked("/symbol").at(-1)?.searchParams.get("include_disputed")).toBe("true");
    // The legend under the graph says what a dashed call means, without hovering.
    const key = screen.getByRole("list", { name: "What the arrows mean" });
    expect(within(key).getByText("Not confirmed").closest("li")?.textContent).toContain("could not confirm it");
    // Relations names it disputed in words.
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(within(inspector).getByRole("tab", { name: "Relations" }));
    const row = (await within(inspector).findByText("guess")).closest("button") as HTMLElement;
    expect(within(row).getByText(/a guess · not confirmed/)).toBeTruthy();
    // References and the Call tree ask for disputed calls too, and name them.
    await openTab(user, inspector, "References");
    const use = (await within(inspector).findByText("guess")).closest("button") as HTMLElement;
    expect(within(use).getByText(/a guess · not confirmed/)).toBeTruthy();
    expect(asked("/references").at(-1)?.searchParams.get("include_disputed")).toBe("true");
    await openTab(user, inspector, "Call tree");
    const call = (await within(inspector).findByText("guess")).closest("li") as HTMLElement;
    expect(within(call).getByText(/a guess · not confirmed/)).toBeTruthy();
    expect(asked("/symbol/calls").at(-1)?.searchParams.get("include_disputed")).toBe("true");
    // Every disputed call is low confidence, so a higher floor turns the toggle off in effect.
    await user.click(await filter(user, /^How sure/));
    await user.click(screen.getByRole("radio", { name: "Sure or likely" }));
    expect(
      (screen.getByRole("checkbox", { name: /Show calls that are not confirmed/ }) as HTMLInputElement).disabled,
    ).toBe(true);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(asked("/graph/focus").at(-1)?.searchParams.get("min_confidence")).toBe("medium"));
    expect(asked("/graph/focus").at(-1)?.searchParams.has("include_disputed")).toBe(false);
    await waitFor(() => expect(asked("/symbol/calls").at(-1)?.searchParams.get("min_confidence")).toBe("medium"));
    expect(asked("/symbol/calls").at(-1)?.searchParams.has("include_disputed")).toBe(false);
    await openTab(user, inspector, "References");
    await waitFor(() => expect(asked("/references").at(-1)?.searchParams.get("min_confidence")).toBe("medium"));
    expect(asked("/references").at(-1)?.searchParams.has("include_disputed")).toBe(false);
  });

  it("exports the focus graph with its steps, edge kinds, confidence and disputed calls (ADR-67)", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    await screen.findByRole("figure", { name: /Focus graph/ });
    await user.click(screen.getByRole("radio", { name: "2 steps" }));
    await user.click(await filter(user, /^How sure/));
    await user.click(screen.getByRole("checkbox", { name: /Show calls that are not confirmed/ }));
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Export" }));
    const box = screen.getByRole("group", { name: "Export the graph" });
    await user.click(within(box).getByRole("button", { name: "Copy" }));
    expect(await within(box).findByText("Copied 4 nodes and 3 edges as Mermaid.")).toBeTruthy();
    expect(await navigator.clipboard.readText()).toBe("flowchart LR");
    const asked = requests.filter((u) => u.pathname.endsWith("/graph/export")).at(-1);
    expect(Object.fromEntries(asked?.searchParams ?? [])).toEqual({
      view: "focus",
      format: "mermaid",
      id: "py:app/area.py:total_area",
      hops: "2",
      min_confidence: "low",
      include_disputed: "true",
    });
  });

  it("opens every box again when another symbol is focused and then the first one again", async () => {
    const user = userEvent.setup();
    const first = "/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file";
    const history = createMemoryHistory({ initialEntries: [first] });
    setup(first, { history });
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    await user.click(within(graph).getByRole("button", { name: "Collapse main.py (1 name)" }));
    expect(within(graph).getByRole("button", { name: "Expand main.py (1 name)" })).toBeTruthy();
    act(() => history.push("/explorer?symbol=py%3Aapp%2Farea.py%3Aperimeter&zoom=file"));
    await screen.findByRole("button", { name: /perimeter in app\/area.py \(in focus\)/ });
    act(() => history.back());
    const again = await screen.findByRole("button", { name: /total_area in app\/area.py \(in focus\)/ });
    const back = again.closest("figure") as HTMLElement;
    expect(within(back).getByRole("button", { name: "Collapse main.py (1 name)" })).toBeTruthy();
    expect(within(back).getByRole("button", { name: /run in main.py/ })).toBeTruthy();
  });

  it("keeps the picture while the symbol picked in it loads, and glides what both show to its new place (ADR-98)", async () => {
    const user = userEvent.setup();
    const { frame } = withMotion();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    const area = within(graph).getByRole("button", { name: "function area in app/area.py" });
    const x = () => Number(area.closest("foreignObject")?.getAttribute("x"));
    const right = x();
    await user.click(area);
    await within(graph).findByRole("button", { name: "function area in app/area.py (in focus)" });
    expect(graph.isConnected && area.isConnected).toBe(true); // the same drawing, never an empty pane between
    expect(x()).toBe(right);
    frame(175);
    const half = x();
    frame(175);
    expect(x()).toBeLessThan(right); // from the callees' column to the middle
    expect(half).toBe((right + x()) / 2);
  });

  it("marks the symbol picked while its picture loads, and lets the person go back to the last one", async () => {
    const user = userEvent.setup();
    const focusGate: { wait?: Promise<void> } = {};
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file", { focusGate });
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    const section = graph.closest("section");
    expect(section?.getAttribute("aria-busy")).toBe("false");
    let answer = () => {};
    focusGate.wait = new Promise((r) => {
      answer = r;
    });
    const area = within(graph).getByRole("button", { name: "function area in app/area.py" });
    expect(area.classList.contains("cx-fnode-root")).toBe(false);
    await user.click(area);
    await waitFor(() => expect(section?.getAttribute("aria-busy")).toBe("true"));
    expect(area.classList.contains("cx-fnode-root")).toBe(true);
    // A wrong pick is undone at once, not after it has loaded.
    await user.click(within(graph).getByRole("button", { name: "function total_area in app/area.py (in focus)" }));
    await waitFor(() => expect(section?.getAttribute("aria-busy")).toBe("false"));
    expect(area.classList.contains("cx-fnode-root")).toBe(false);
    answer();
  });

  it("says nothing calls a symbol only of the one it has drawn, not of the next while that loads", async () => {
    const focusGate: { wait?: Promise<void> } = {};
    const history = createMemoryHistory({
      initialEntries: ["/explorer?symbol=py%3Aapp%2Farea.py%3Alonely&zoom=file"],
    });
    setup("", { history, focusGate });
    expect(await screen.findByText("Nothing calls, reads or tests this.")).toBeTruthy();
    let answer = () => {};
    focusGate.wait = new Promise((r) => {
      answer = r;
    });
    act(() => history.push("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file"));
    await waitFor(() => expect(screen.queryByText("Nothing calls, reads or tests this.")).toBeNull());
    expect(screen.queryByRole("figure", { name: /Focus graph/ })).toBeNull(); // the next one is not here yet
    answer();
    expect(await screen.findByRole("figure", { name: /Focus graph/ })).toBeTruthy();
  });

  it("puts no note about cut, hidden or disputed links beside a drawing of the symbol before", async () => {
    const user = userEvent.setup();
    const focusGate: { wait?: Promise<void> } = {};
    const history = createMemoryHistory({
      initialEntries: ["/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file"],
    });
    const requests = setup("", { history, focusGate });
    await screen.findByRole("figure", { name: /Focus graph/ });
    await user.click(await filter(user, /^Kinds/));
    await user.click(screen.getByRole("checkbox", { name: "Tests" }));
    await user.keyboard("{Escape}");
    const pane = screen.getByRole("region", { name: "Focus" });
    const notes = () =>
      [/only the first 3 are drawn/, /hidden by the Kinds/, /1 possible caller is/, /2 possible calls are/].map(
        (text) => within(pane).queryByText(text) !== null,
      );
    await waitFor(() => expect(notes()).toEqual([true, true, false, false]));
    let answer = () => {};
    focusGate.wait = new Promise((r) => {
      answer = r;
    });
    act(() => history.push("/explorer?symbol=py%3Aapp%2Farea.py%3Adoubted&zoom=file"));
    // The next symbol's own facts are here, its disputed calls among them; its drawing is not.
    await screen.findByRole("heading", { name: /doubted/ });
    expect(requests.some((u) => u.pathname.endsWith("/symbol") && u.search.includes("doubted"))).toBe(true);
    expect(pane.getAttribute("aria-busy")).toBe("true");
    expect(notes()).toEqual([false, false, false, false]);
    answer();
    await waitFor(() => expect(notes()).toEqual([true, true, true, true]));
  });

  it("scrolls the symbol in focus into view when another is picked, not when a box folds", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    Object.defineProperty(graph, "clientWidth", { value: 300 });
    Object.defineProperty(graph, "clientHeight", { value: 1000 });
    const scrollTo = vi.fn();
    graph.scrollTo = scrollTo as typeof graph.scrollTo;
    await user.click(within(graph).getByRole("button", { name: "Collapse main.py (1 name)" }));
    expect(scrollTo).not.toHaveBeenCalled();
    await user.click(within(graph).getByRole("button", { name: "function area in app/area.py" }));
    const root = await within(graph).findByRole("button", { name: "function area in app/area.py (in focus)" });
    const box = root.closest("foreignObject");
    expect(scrollTo).toHaveBeenCalledTimes(1);
    // The symbol's column is in the middle of the pane, give or take its inset in its file's box.
    const middle = 24 + Number(box?.getAttribute("x")) + Number(box?.getAttribute("width")) / 2;
    expect(Math.abs(scrollTo.mock.calls[0]?.[0].left + 150 - middle)).toBeLessThan(20);
  });

  it("scrolls the graph only when the symbol in focus is out of view, and then to its middle", () => {
    expect(scrollFor(100, 400, 150, 200)).toBe(100);
    expect(scrollFor(100, 400, 450, 200)).toBe(350);
    expect(scrollFor(500, 400, 20, 200)).toBe(0);
  });

  it("slides the panes when picking a symbol opens a folded inspector (ADR-98)", async () => {
    const user = userEvent.setup();
    const { slides } = withMotion();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    const inspector = document.querySelector(".cx-inspector") as HTMLElement;
    inspector.getBoundingClientRect = () => {
      const width = inspector.classList.contains("cx-pane-collapsed") ? 44 : 360;
      return new DOMRect(1440 - width, 0, width, 800);
    };
    await user.click(screen.getByRole("button", { name: "Hide inspector" }));
    slides.length = 0;
    await user.click(within(graph).getByRole("button", { name: "function area in app/area.py" }));
    await screen.findByRole("button", { name: "Hide inspector" });
    expect(slides.filter((s) => s.el === inspector).map((s) => s.frames[0]?.transform)).toEqual([
      "translate(316px, 0px)",
    ]);
  });

  it("draws callers left and callees right, in file boxes, with a table view, and refocuses on click", async () => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    const graph = await screen.findByRole("figure", { name: /Focus graph/ });
    const root = within(graph).getByRole("button", { name: "function total_area in app/area.py (in focus)" });
    const caller = within(graph).getByRole("button", { name: "function run in main.py" });
    const callee = within(graph).getByRole("button", { name: "function area in app/area.py" });
    const x = (el: HTMLElement) => Number(el.closest("foreignObject")?.getAttribute("x"));
    expect(x(caller)).toBeLessThan(x(root));
    expect(x(callee)).toBeGreaterThan(x(root));
    expect(within(graph).getAllByText("tests/test_area.py").length).toBeGreaterThan(0); // a file box header
    // Every edge is named in words on hover, with its line, resolver and confidence.
    expect(within(graph).getByText("run calls total_area at line 4 · a guess")).toBeTruthy();
    // At 1 step there are no fewer steps to choose, so the cap note says so plainly.
    expect(screen.getByText(/only the first 3 are drawn/)).toBeTruthy();
    // Every line ends in the one arrow, in the colour of how sure it is; its style says what sort of link it is.
    const guess = within(graph).getByText("run calls total_area at line 4 · a guess").closest("path");
    expect(guess?.getAttribute("class")).toBe("cx-fedge cx-fedge-runs cx-fedge-guess");
    expect(guess?.getAttribute("marker-end")).toBe("url(#cx-focus-head-guess)");
    const testEdge = graph.querySelector('path[data-kind="tests"]');
    expect(testEdge?.getAttribute("class")).toContain("cx-fedge-tests");
    expect(testEdge?.getAttribute("marker-end")).toMatch(/^url\(#cx-focus-head-(sure|likely|guess)\)$/);
    expect(graph.querySelector("#cx-focus-head-guess .cx-head-guess")).toBeTruthy();
    const key = screen.getByRole("list", { name: "What the arrows mean" });
    expect(within(key).getByText("A guess").closest("li")?.textContent).toContain("only the name matches");
    // Both enter the left side of the symbol in focus; one is a guess and one likely, so their heads stand apart.
    const endY = (el?: Element | null) => Number(el?.getAttribute("d")?.split(" ").at(-1));
    expect(endY(guess) - endY(testEdge)).toBe(9);

    // Filters narrow the walk on the server, and say so in words.
    const lastFocus = () => requests.filter((u) => u.pathname.endsWith("/graph/focus")).at(-1);
    await user.click(await filter(user, /^Edges/));
    await user.click(screen.getByRole("checkbox", { name: "Tests" }));
    await waitFor(() =>
      expect(lastFocus()?.searchParams.get("kinds")).toBe("calls,reads,writes,references,inherits,overrides,imports"),
    );
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: /Edges · 6 of 7/ })).toBeTruthy();
    await user.click(await filter(user, /^How sure/));
    await user.click(screen.getByRole("radio", { name: "Sure only" }));
    await waitFor(() => expect(lastFocus()?.searchParams.get("min_confidence")).toBe("high"));
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(lastFocus()?.searchParams.get("kinds")).toBeNull());
    expect(lastFocus()?.searchParams.get("min_confidence")).toBe("low");

    await user.click(screen.getByRole("radio", { name: "2 steps" }));
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/graph/focus"))
          .at(-1)
          ?.searchParams.get("hops"),
      ).toBe("2"),
    );

    await user.click(screen.getByRole("button", { name: "Show as table" }));
    expect(screen.getByRole("row", { name: /test_total tests total_area/ })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Show as graph" }));

    await user.click(
      within(await screen.findByRole("figure", { name: /Focus graph/ })).getByRole("button", {
        name: "function run in main.py",
      }),
    );
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/graph/focus"))
          .at(-1)
          ?.searchParams.get("id"),
      ).toBe("py:main.py:run"),
    );
  });
});

describe("file tree under the Symbols filter", () => {
  it("hides outline rows by kind and lifts shown members of a hidden class to the file", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area&zoom=file");
    await screen.findByRole("figure", { name: /Focus graph/ });
    await user.click(await filter(user, /^Kinds/));
    await user.click(screen.getByRole("checkbox", { name: "Classes and types" }));
    await user.keyboard("{Escape}");
    const tree = screen.getByRole("treegrid", { name: "Files" });
    await user.click(within(tree).getByText("app/"));
    await user.keyboard("{ArrowRight}");
    await user.click(await within(tree).findByText("area.py"));
    await user.keyboard("{ArrowRight}");
    expect(await within(tree).findByText("area")).toBeTruthy();
    expect(within(tree).queryByText("Shape")).toBeNull();
    expect(within(tree).getByText("1 name is hidden by the Kinds filter.")).toBeTruthy();
    // With functions, methods and classes all off, the file says why it shows nothing.
    await user.click(await filter(user, /^Kinds/));
    for (const name of ["Functions", "Methods"]) await user.click(screen.getByRole("checkbox", { name }));
    await user.keyboard("{Escape}");
    expect(await within(tree).findByText("Nothing matches these filters. Clear filters to see them all.")).toBeTruthy();
    // Leaving the symbol keeps the bar while a filter is on, so the tree can still be cleared.
    await user.click(screen.getByRole("link", { name: "Explorer" }));
    await waitFor(() => expect(screen.queryByRole("figure", { name: /Focus graph/ })).toBeNull());
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.queryByRole("button", { name: /^Kinds/ })).toBeNull();
    expect(await within(tree).findByText("Shape")).toBeTruthy();
  });
});

describe("showCommand", () => {
  it("quotes arguments with spaces", () => {
    expect(showCommand(["/Applications/My Editor", "{path}"])).toBe('"/Applications/My Editor" {path}');
  });
});

describe("filterOutline", () => {
  const item = (name: string, kind: string, children: OutlineItem[] = []): OutlineItem => ({
    ...sym(name, kind),
    children,
  });
  it("keeps everything with no filter and drops a hidden language", () => {
    const items = [item("Shape", "class", [item("area", "method")]), item("total_area", "function")];
    expect(filterOutline(items, NO_FILTERS)).toEqual(items);
    expect(filterOutline(items, { ...NO_FILTERS, hideLangs: ["py"] })).toEqual([]);
  });
  it("drops hidden kinds and lifts shown children of a hidden parent", () => {
    const items = [item("Shape", "class", [item("area", "method"), item("side", "attribute")])];
    const out = filterOutline(items, { ...NO_FILTERS, symbols: ["method"] });
    expect(out.map((s) => [s.name, s.children.length])).toEqual([["area", 0]]);
    const kept = filterOutline(items, { ...NO_FILTERS, symbols: ["class", "method"] });
    expect(kept.map((s) => [s.name, s.children.map((c) => c.name)])).toEqual([["Shape", ["area"]]]);
  });
});

describe("open in editor", () => {
  const open = async (opts: Options) => {
    const user = userEvent.setup();
    const requests = setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", opts);
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Open in editor" }));
    const dialog = await screen.findByRole("dialog", { name: "Open in editor" });
    return { user, requests, dialog };
  };
  it("offers the VS Code and JetBrains links, and how to set a command when none is set", async () => {
    const { requests, dialog } = await open({});
    expect(within(dialog).getByRole("link", { name: "VS Code" }).getAttribute("href")).toBe(
      "vscode://file/src/shapes/app/area.py:3:1",
    );
    expect(within(dialog).getByRole("link", { name: "JetBrains IDE" }).getAttribute("href")).toContain("idea://open");
    expect(within(dialog).getByText("codeithax editor set -- PROGRAM ARGS")).toBeTruthy();
    expect(within(dialog).queryByRole("button", { name: "Your command" })).toBeNull();
    expect(within(dialog).queryByRole("textbox")).toBeNull(); // the command is never edited here (ADR-30)
    const asked = requests.find((u) => u.pathname === "/api/v1/ws/w1/editor");
    expect(asked?.searchParams.get("id")).toBe("py:app/area.py:total_area");
  });
  it("shows the person's command and runs it on the server", async () => {
    const { user, requests, dialog } = await open({ editorCommand: ["code", "-g", "{path}:{line}"] });
    expect(await within(dialog).findByText("code -g {path}:{line}")).toBeTruthy();
    await user.click(within(dialog).getByRole("button", { name: "Your command" }));
    expect(await within(dialog).findByText("Started.")).toBeTruthy();
    expect(requests.some((u) => u.pathname === "/api/v1/ws/w1/editor/open")).toBe(true);
  });
  it("tells a server failure from a missing symbol, and says when the command cannot be read", async () => {
    const user = userEvent.setup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { editorLinks: 500 });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Open in editor" }));
    const failed = await screen.findByRole("dialog", { name: "Open in editor" });
    expect(await within(failed).findByText("Could not get the editor links. Reload to try again.")).toBeTruthy();
    cleanup();
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { editorLinks: 404 });
    const again = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(again).findByRole("button", { name: "Open in editor" }));
    const gone = await screen.findByRole("dialog", { name: "Open in editor" });
    expect(await within(gone).findByText("This is not in the project any more. Search again.")).toBeTruthy();
    cleanup();
    const { dialog } = await open({ editorCommand: ["code"], editorSettings: 500 });
    expect(await within(dialog).findByText("Could not read your editor command.")).toBeTruthy();
  });
  it("says why the command could not start", async () => {
    const { user, dialog } = await open({ editorCommand: ["nano-x"], editorOpen: 422 });
    await user.click(await within(dialog).findByRole("button", { name: "Your command" }));
    expect(await within(dialog).findByText("cannot start 'nano-x': not found")).toBeTruthy();
  });
});

describe("tree outline states", () => {
  it.each([
    ["empty", "No functions or classes."],
    [404, "Not indexed."],
    [500, "Could not load what is in this file."],
  ] as const)("outline %s shows %s", async (outline, text) => {
    const user = userEvent.setup();
    setup("/explorer", { outline });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await user.click(within(tree).getByText("app/"));
    await user.keyboard("{ArrowRight}");
    await user.click(await within(tree).findByText("area.py"));
    await user.keyboard("{ArrowRight}");
    expect(await within(tree).findByText(text)).toBeTruthy();
  });
});

describe("buildTree", () => {
  it("nests files under their folders", () => {
    const f = (path: string) => ({ path, lang: "py" }) as FileItem;
    const root = buildTree([f("a/b/c.py"), f("a/d.py"), f("e.py")]);
    expect(root.files.map((x) => x.path)).toEqual(["e.py"]);
    const a = root.folders.get("a");
    expect(a?.files.map((x) => x.path)).toEqual(["a/d.py"]);
    expect(a?.folders.get("b")?.files.map((x) => x.path)).toEqual(["a/b/c.py"]);
  });
});

describe("References with every language hidden", () => {
  it("shows no uses and asks the server nothing, rather than dropping the language filter", async () => {
    const requests: string[] = [];
    const fetch = (async (req: Request) => {
      requests.push(req.url);
      return new Response("{}", { status: 500 });
    }) as unknown as typeof globalThis.fetch;
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ApiContext.Provider value={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })}>
          <References
            ws="w1"
            id="py:app/area.py:total_area"
            filters={{ ...NO_FILTERS, hideLangs: ["py"] }}
            langs={["py"]}
            onSelect={() => {}}
          />
        </ApiContext.Provider>
      </QueryClientProvider>,
    );
    expect(screen.getByText("No uses match these filters. Clear filters to see them all.")).toBeTruthy();
    expect(requests).toEqual([]);
  });
});

describe("pruneCalls", () => {
  it("drops a hidden symbol's whole branch and counts what it hid", () => {
    const n = (id: string, kind: string) => ({ id: `py:m.py:${id}`, name: id, path: "m.py", kind, depth: 0 });
    const e = (src: string, dst: string) => ({
      src: `py:m.py:${src}`,
      dst: `py:m.py:${dst}`,
      confidence: "high" as const,
      resolver: "jedi",
      line: 1,
      disputed: false,
    });
    const tree = buildCallTree({
      root: "py:m.py:a",
      direction: "out",
      depth: 3,
      nodes: [n("a", "function"), n("b", "method"), n("c", "function"), n("d", "function")],
      edges: [e("a", "b"), e("b", "c"), e("a", "d")],
      truncated: false,
      unfollowed: 0,
      disputed: 0,
    });
    expect(pruneCalls(tree, NO_FILTERS)).toEqual({ kept: tree, hidden: 0 });
    const { kept, hidden } = pruneCalls(tree, { ...NO_FILTERS, symbols: ["function"] });
    expect(kept.map((b) => b.node.name)).toEqual(["d"]);
    expect(hidden).toBe(2);
  });
});

describe("buildCallTree", () => {
  it("stops at a symbol it already expanded, so recursion ends", () => {
    const n = (id: string) => ({ id, name: id, path: "m.py", kind: "function", depth: 0 });
    const e = (src: string, dst: string) => ({
      src,
      dst,
      confidence: "high" as const,
      resolver: "jedi",
      line: 1,
      disputed: false,
    });
    const tree = buildCallTree({
      root: "a",
      direction: "out",
      depth: 3,
      nodes: [n("a"), n("b")],
      edges: [e("a", "b"), e("b", "a")],
      truncated: false,
      unfollowed: 0,
      disputed: 0,
    });
    expect(tree[0]?.node.id).toBe("b");
    expect(tree[0]?.children[0]?.node.id).toBe("a");
    expect(tree[0]?.children[0]?.seen).toBe(true);
    expect(tree[0]?.children[0]?.children).toEqual([]);
  });
});

describe("inspector header helpers", () => {
  it("breaks a qualified name only after its dots", () => {
    const { container } = render(<h2>{breakable("billing.Invoice.apply")}</h2>);
    expect(container.innerHTML).toBe("<h2>billing.<wbr>Invoice.<wbr>apply</h2>");
    cleanup();
  });

  it("splits a docstring into its first paragraph and the rest", () => {
    expect(splitDocstring("Sums the lines,\n  then tax.\n\nArgs:\n  x: y")).toEqual([
      "Sums the lines, then tax.",
      "Args:\n  x: y",
    ]);
    expect(splitDocstring(null)).toEqual(["", ""]);
    expect(splitDocstring("One line.")).toEqual(["One line.", ""]);
  });

  it("shows a docstring's inline code as code, without its quoting marks", () => {
    const { container } = render(
      <p>{withCode("Takes ``kind`` or `lang`; see :func:`search` and :py:class:`a.B`. A ` alone stays, ``x` too.")}</p>,
    );
    expect(container.innerHTML).toBe(
      "<p>Takes <code>kind</code> or <code>lang</code>; see <code>search</code> and <code>a.B</code>. A ` alone stays, ``x` too.</p>",
    );
    cleanup();
  });

  it("sets inline code as code in the header summary and above the code, and keeps the whole signature in its tooltip", async () => {
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { docstring: "Calls ``area`` for each `shape`." });
    let inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const summary = await within(inspector).findByTitle("Calls ``area`` for each `shape`.");
    expect([...summary.querySelectorAll("code")].map((c) => c.textContent)).toEqual(["area", "shape"]);
    const sig = within(inspector).getByText("def total_area(w, h)");
    expect(sig.getAttribute("title")).toBe("def total_area(w, h)");
    cleanup();
    const long = `${"Sums every ``line`` item. ".repeat(10).trim()}\n\nArgs: none.`;
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { docstring: long });
    inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await within(inspector).findByTitle(/^Sums every/);
    const reading = inspector.querySelector(".cx-reading");
    expect(reading?.querySelectorAll("code")).toHaveLength(10);
    expect(reading?.textContent).not.toContain("``");
  });

  it("shows a summary the header may cut in full above the code, and in its tooltip", async () => {
    const long = `${"Sums every line item. ".repeat(10).trim()}\n\nArgs: none.`;
    setup("/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area", { docstring: long });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const summary = await within(inspector).findByTitle(/^Sums every line item/);
    expect(summary.className).toBe("cx-symbol-summary");
    expect(summary.textContent?.length).toBeGreaterThan(SUMMARY_SHOWN);
    expect(inspector.querySelector(".cx-reading")?.textContent).toBe(long);
  });

  it("lists above the code what the project's docs say of the symbol, and nothing when they do not name it", async () => {
    const user = userEvent.setup();
    const at = "/explorer?symbol=py%3Aapp%2Farea.py%3Atotal_area";
    setup(at, {
      docs: [
        { path: "docs/adr.md", line: 12, heading: "Why areas", text: "`total_area` rounds up." },
        { path: "README.md", line: 3, heading: "", text: "Start with `total_area`." },
      ],
    });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByText("Named in 3 sections of the project's docs"));
    const rows = within(within(inspector).getByRole("list", { name: "In the project's docs" })).getAllByRole(
      "listitem",
    );
    expect(rows.map((r) => r.textContent)).toEqual([
      "Why areas docs/adr.md:12total_area rounds up.",
      "README.md README.md:3Start with total_area.",
    ]);
    expect(rows[0]?.querySelector("code")?.textContent).toBe("total_area");
    expect(within(inspector).getByText("The first 2 are shown.")).toBeTruthy();
    cleanup();
    setup(at);
    await screen.findByRole("complementary", { name: "Inspector" });
    await screen.findByText(/Click a name to go to its definition/);
    expect(screen.queryByText(/of the project's docs/)).toBeNull();
    cleanup();
    setup(at, { docs: 500 });
    expect(await screen.findByText(/Could not look in the docs\./)).toBeTruthy();
  });
});
