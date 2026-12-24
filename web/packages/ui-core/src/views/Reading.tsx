import { ApiError } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { useEffect } from "react";
import { must, useApi } from "../api.tsx";
import type { Edge, OutlineItem } from "../model.ts";
import { useWorkspace } from "../workspace.ts";
import { CONFIDENCE_MARK, ConfidenceLegend, means } from "./explorer/Evidence.tsx";
import { useDefinition } from "./explorer/SourceNames.tsx";
import { splitDocstring } from "./explorer/SymbolInspector.tsx";
import { MarkedLines, MarksLegend, useLineMarks } from "./MarkedCode.tsx";
import { Markdown } from "./notes/markdown.tsx";
import { type Note, useNotes } from "./notes/NoteParts.tsx";
import { withCode } from "./withCode.tsx";
import { nameOf, num, plural } from "./words.ts";

const SURE: Edge["confidence"][] = ["low", "medium", "high"];
const NONE = { id: "", path: "" };

const route = getRouteApi("/read");

/** The line a note sits beside: its block's first line, else the first line of the symbol it is on (the
 * one read or a member of it, from `starts`); undefined when that line is not known here. */
export const noteLine = (n: Note, starts: Map<string, number>): number | undefined =>
  n.block_lines?.[0] ?? (n.anchor_symbol ? starts.get(n.anchor_symbol) : undefined);

const HOLDS = new Set(["class", "struct", "interface", "namespace", "cell"]);

/** What a file offers to read, in its order: functions, classes, a notebook's cells, and what a class or a
 * cell holds (not what is nested in a function, which is read with it). */
export function readable(items: OutlineItem[]): OutlineItem[] {
  return items.flatMap((s) => {
    const inner = HOLDS.has(s.kind) || s.kind === "module" ? readable(s.children) : [];
    return s.kind === "function" || s.kind === "method" || HOLDS.has(s.kind) || s.kind === "enum"
      ? [s, ...inner]
      : inner;
  });
}

/** The ones before and after a symbol in its file: neither holds it nor is inside it. */
export function neighbours(items: OutlineItem[], s: { start_line: number; end_line: number }) {
  const all = readable(items).sort((a, b) => a.start_line - b.start_line);
  return {
    before: all.filter((x) => x.end_line < s.start_line).at(-1),
    after: all.find((x) => x.start_line > s.end_line),
  };
}

/** Reading mode (spec: Reading mode; Screens.md): one symbol in a centred column with nothing else on
 * screen: its kind, callers and tests, name and summary, its code with a coverage mark beside each line,
 * and its open notes in the margin beside their lines. A name in the code opens what it refers to, here; the
 * functions it calls and its neighbours in the file are links under the code, J and K the keys for the
 * neighbours. Esc or G goes back to the Explorer on it. */
export function ReadingScreen() {
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const id = route.useSearch().symbol ?? "";
  const api = useApi();
  const navigate = useNavigate();
  const detail = useQuery({
    queryKey: ["symbol", ws, id, {}],
    enabled: Boolean(ws && id),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id } } })).data),
  });
  const s = detail.data;
  const outline = useQuery({
    queryKey: ["outline", ws, s?.path],
    enabled: Boolean(s),
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/outline", { params: { path: { ws }, query: { path: s?.path ?? "" } } })).data,
      ),
  });
  const { before, after } = neighbours(s ? (outline.data?.items ?? []) : [], s ?? { start_line: 0, end_line: 0 });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return;
      const t = e.target as HTMLElement | null;
      if (t?.closest("input, textarea, select, [contenteditable='true']")) return;
      if (e.key === "Escape" || e.key === "g") {
        e.preventDefault();
        navigate({ to: "/explorer", search: id ? { symbol: id } : {} });
      }
      const to = e.key === "j" ? after?.id : e.key === "k" ? before?.id : undefined;
      if (to) navigate({ to: "/read", search: { symbol: to } });
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [id, navigate, before?.id, after?.id]);

  const source = useQuery({
    queryKey: ["source", ws, s?.path, s?.start_line, s?.end_line],
    enabled: Boolean(s),
    queryFn: async () => {
      const query = { path: s?.path ?? "", start: s?.start_line, end: s?.end_line };
      return must((await api.GET("/api/v1/ws/{ws}/source", { params: { path: { ws }, query } })).data);
    },
  });
  const { tests, measured, marks } = useLineMarks(ws, id, s);
  // The open notes in the file, of which those on this symbol or anything inside it are shown.
  const notes = useNotes(ws, { prefix: s?.path ?? "", status: "open" }, Boolean(s));

  const { note, goTo } = useDefinition(ws, s ?? NONE, (to) => navigate({ to: "/read", search: { symbol: to } }));

  if (!id) return <p className="cx-empty cx-reading-empty">Open a function or class, then press R to read it.</p>;
  if (detail.isError)
    return (
      <p className="cx-empty cx-reading-empty">
        {detail.error instanceof ApiError && detail.error.problem.status === 404
          ? "This is not in the project any more."
          : `Could not load this code. ${detail.error.message}`}{" "}
        <Link to="/explorer">Back to the Explorer</Link>
      </p>
    );
  if (!s) return <p className="cx-empty cx-reading-empty cx-wait">Loading.</p>;

  const starts = new Map([[s.id, s.start_line], ...s.children.map((c): [string, number] => [c.id, c.start_line])]);
  const inside = (anchor: string | null) => anchor === s.id || Boolean(anchor?.startsWith(`${s.id}.`));
  const byLine = new Map<number, Note[]>();
  for (const n of notes.data?.items ?? []) {
    if (!inside(n.anchor_symbol)) continue;
    const l = noteLine(n, starts);
    if (l === undefined || l < s.start_line || l > s.end_line) continue;
    byLine.set(l, [...(byLine.get(l) ?? []), n]);
  }
  const [summary] = splitDocstring(s.docstring);
  const testCount = tests.data?.length;
  const folders = s.path.split("/");
  // The lists hold every incoming relation (imports, reads, tests too); the line counts call sites.
  const callers = s.callers.filter((e) => e.kind === "calls").length;
  // Reading mode never lists disputed calls, so the count says when there are some.
  // Each function once, at the surest of its calls.
  const calls = new Map<string, Edge>();
  for (const e of s.callees) {
    const had = calls.get(e.other_id);
    if (
      e.kind === "calls" &&
      e.other_id !== s.id &&
      (!had || SURE.indexOf(e.confidence) > SURE.indexOf(had.confidence))
    )
      calls.set(e.other_id, e);
  }
  const possible = s.disputed?.calls_in ?? 0;
  return (
    <article key={s.id} className="cx-reading-mode" aria-label={`Reading ${nameOf(s)}`}>
      <header className="cx-reading-top">
        <span className="cx-faint">
          {folders.join(" / ")} / <strong className="cx-mono">{nameOf(s)}</strong>
        </span>
        <span className="cx-faint">
          Reading mode · <kbd className="cx-kbd">Esc</kbd> or <kbd className="cx-kbd">G</kbd> back to the graph
        </span>
      </header>
      <p className="cx-faint cx-reading-meta">
        {s.kind === "method" ? "Method" : s.kind === "function" ? "Function" : s.kind} · {plural(callers, "caller")}
        {possible > 0 && ` · ${num(possible)} more not confirmed`}
        {s.is_test ? " · a test" : testCount !== undefined && ` · ${plural(testCount, "test")}`}
      </p>
      <h1 className="cx-reading-name">{nameOf(s)}</h1>
      {summary && <p className="cx-reading-summary">{withCode(summary)}</p>}
      {source.isError && <p className="cx-empty">Could not load the source. {source.error.message}</p>}
      {source.data && (
        <div className="cx-reading-body">
          <MarkedLines
            label={`${s.path}, lines ${s.start_line} to ${s.end_line}`}
            start={source.data.start_line}
            lines={source.data.lines}
            marks={marks}
            path={s.path}
            onName={goTo}
            aside={(line) => {
              const here = byLine.get(line) ?? [];
              return here.length === 0 ? null : (
                <aside className="cx-reading-notes" aria-label={`Notes on line ${line}`}>
                  {here.map((n) => (
                    <div key={n.id} className="cx-reading-note">
                      <p className="cx-faint">
                        Line {line} · {n.author ?? (n.author_kind === "agent" ? "an agent" : "someone")}
                      </p>
                      <Markdown text={n.body} />
                    </div>
                  ))}
                </aside>
              );
            }}
          />
        </div>
      )}
      {note && (
        <p className="cx-reading-said" role="status">
          {note}
        </p>
      )}
      <nav className="cx-reading-next" aria-label="Read on">
        {calls.size > 0 && (
          <p>
            <span className="cx-faint">It calls</span>{" "}
            {[...calls.values()].map((e) => (
              <span key={e.other_id}>
                {CONFIDENCE_MARK[e.confidence] && (
                  <span className="cx-conf-mark" title={means(e.confidence, e.resolver)}>
                    {CONFIDENCE_MARK[e.confidence]}
                  </span>
                )}
                <Link to="/read" search={{ symbol: e.other_id }} className="cx-link cx-mono" title={e.other_path}>
                  {e.other_name}
                </Link>
              </span>
            ))}
          </p>
        )}
        <ConfidenceLegend items={[...calls.values()]} />
        {(before || after) && (
          <p>
            <span className="cx-faint">In this file</span>{" "}
            {before && (
              <span>
                <kbd className="cx-kbd">K</kbd>{" "}
                <Link to="/read" search={{ symbol: before.id }} className="cx-link cx-mono">
                  ← {nameOf(before)}
                </Link>
              </span>
            )}
            {after && (
              <span>
                <Link to="/read" search={{ symbol: after.id }} className="cx-link cx-mono">
                  {nameOf(after)} →
                </Link>{" "}
                <kbd className="cx-kbd">J</kbd>
              </span>
            )}
          </p>
        )}
      </nav>
      {source.data?.stale && <p className="cx-faint">The file changed since it was indexed: lines may be off.</p>}
      <MarksLegend tests={tests.data} measured={measured} marked={marks.size}>
        <Link to="/explorer" search={{ symbol: s.id, tab: "notes" }}>
          Add a note
        </Link>
      </MarksLegend>
    </article>
  );
}
