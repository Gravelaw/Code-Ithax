import { ApiError } from "@codeithax/api-client";
import { useQueries, useQuery } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { useEffect } from "react";
import { must, useApi } from "../api.tsx";
import { KIND_TAG } from "../model.ts";
import { useWorkspace } from "../workspace.ts";
import { splitDocstring } from "./explorer/SymbolInspector.tsx";
import { type Note, useNotes } from "./notes/NoteParts.tsx";
import "./reading.css";

const route = getRouteApi("/read");

/** Linked tests whose coverage is read for the marks; a symbol with more shows the first ones. */
export const COVERAGE_TESTS = 20;

export type Mark = "failing" | "covered" | "missed";
const MARK_WORDS: Record<Mark, string> = {
  failing: "a failing test runs here",
  covered: "covered",
  missed: "not covered",
};

/** Each line's mark: a line a failing test ran is failing, else covered when any linked test ran it, else
 * not covered when the coverage tool counts it as a statement no test reached; other lines get none. */
export function lineMarks(covered: Set<number>, failing: Set<number>, missed: Set<number>): Map<number, Mark> {
  const out = new Map<number, Mark>();
  for (const l of missed) out.set(l, "missed");
  for (const l of covered) out.set(l, "covered");
  for (const l of failing) out.set(l, "failing");
  return out;
}

/** The line a note sits beside: its block's first line, else the first line of the symbol it is on (the
 * one read or a member of it, from `starts`); undefined when that line is not known here. */
export const noteLine = (n: Note, starts: Map<string, number>): number | undefined =>
  n.block_lines?.[0] ?? (n.anchor_symbol ? starts.get(n.anchor_symbol) : undefined);

/** Reading mode (spec: Reading mode; Screens.md): one symbol in a centred column with nothing else on
 * screen: its kind, callers and tests, name and summary, its code with a coverage mark beside each line,
 * and its open notes in the margin beside their lines. Esc or G goes back to the Explorer on it. */
export function ReadingScreen() {
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const id = route.useSearch().symbol ?? "";
  const api = useApi();
  const navigate = useNavigate();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return;
      const t = e.target as HTMLElement | null;
      if (t?.closest("input, textarea, select, [contenteditable='true']")) return;
      if (e.key === "Escape" || e.key === "g") {
        e.preventDefault();
        navigate({ to: "/explorer", search: id ? { symbol: id } : {} });
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [id, navigate]);

  const detail = useQuery({
    queryKey: ["symbol", ws, id, {}],
    enabled: Boolean(ws && id),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id } } })).data),
  });
  const s = detail.data;
  const source = useQuery({
    queryKey: ["source", ws, s?.path, s?.start_line, s?.end_line],
    enabled: Boolean(s),
    queryFn: async () => {
      const query = { path: s?.path ?? "", start: s?.start_line, end: s?.end_line };
      return must((await api.GET("/api/v1/ws/{ws}/source", { params: { path: { ws }, query } })).data);
    },
  });
  const tests = useQuery({
    queryKey: ["tests-for", ws, id],
    enabled: Boolean(ws && id),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/tests/for", { params: { path: { ws }, query: { id } } })).data).items,
  });
  const measured = (tests.data ?? []).filter((t) => t.link_types.includes("coverage")).slice(0, COVERAGE_TESTS);
  const coverage = useQueries({
    queries: measured.map((t) => ({
      queryKey: ["test-coverage", ws, t.id],
      queryFn: async () =>
        must(
          (await api.GET("/api/v1/ws/{ws}/tests/coverage", { params: { path: { ws }, query: { test: t.id } } })).data,
        ),
    })),
  });
  const unreached = useQuery({
    queryKey: ["test-unreached", ws, s?.path, "reading"],
    enabled: Boolean(s),
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/tests/unreached", {
            params: { path: { ws }, query: { prefix: s?.path ?? "" } },
          })
        ).data,
      ),
  });
  // The open notes in the file, of which those on this symbol or anything inside it are shown.
  const notes = useNotes(ws, { prefix: s?.path ?? "", status: "open" }, Boolean(s));

  if (!id) return <p className="cx-empty cx-reading-empty">Open a symbol, then press R to read it.</p>;
  if (detail.isError)
    return (
      <p className="cx-empty cx-reading-empty">
        {detail.error instanceof ApiError && detail.error.problem.status === 404
          ? "This symbol is not in the index any more."
          : `Could not load this symbol. ${detail.error.message}`}{" "}
        <Link to="/explorer">Back to the Explorer</Link>
      </p>
    );
  if (!s) return <p className="cx-empty cx-reading-empty">Loading.</p>;

  const covered = new Set<number>();
  const failing = new Set<number>();
  coverage.forEach((c, i) => {
    const t = measured[i];
    for (const item of c.data?.items ?? []) {
      if (item.symbol_id !== s.id || item.stale) continue;
      for (const l of item.lines) {
        covered.add(l);
        if (t?.last_status === "failed" || t?.last_status === "error") failing.add(l);
      }
    }
  });
  const file = unreached.data?.items.find((f) => f.path === s.path);
  const missed = new Set((file?.missing ?? []).filter((l) => l >= s.start_line && l <= s.end_line));
  const marks = lineMarks(covered, failing, missed);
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
  return (
    <article className="cx-reading-mode" aria-label={`Reading ${s.qualname}`}>
      <header className="cx-reading-top">
        <span className="cx-faint">
          {folders.join(" / ")} / <strong className="cx-mono">{s.qualname}</strong>
        </span>
        <span className="cx-faint">
          Reading mode · <kbd className="cx-kbd">Esc</kbd> or <kbd className="cx-kbd">G</kbd> back to the graph
        </span>
      </header>
      <p className="cx-faint cx-reading-meta">
        {KIND_TAG[s.kind] === "fn" ? (s.kind === "method" ? "Method" : "Function") : s.kind} ·{" "}
        {s.callers.length === 1 ? "1 caller" : `${s.callers.length} callers`}
        {testCount !== undefined && ` · ${testCount === 1 ? "1 test" : `${testCount} tests`}`}
      </p>
      <h1 className="cx-reading-name">{s.qualname}</h1>
      {summary && <p className="cx-reading-summary">{summary}</p>}
      {source.isError && <p className="cx-empty">Could not load the source. {source.error.message}</p>}
      {source.data && (
        <div className="cx-reading-body">
          <ol className="cx-reading-code" aria-label={`${s.path}, lines ${s.start_line} to ${s.end_line}`}>
            {source.data.lines.map((text, i) => {
              const line = source.data.start_line + i;
              const mark = marks.get(line);
              const here = byLine.get(line) ?? [];
              return (
                <li key={line} className="cx-reading-line" value={line}>
                  {mark ? (
                    <span
                      className={`cx-reading-mark cx-reading-${mark}`}
                      role="img"
                      title={MARK_WORDS[mark]}
                      aria-label={MARK_WORDS[mark]}
                    />
                  ) : (
                    <span className="cx-reading-mark" />
                  )}
                  <span className="cx-reading-no" aria-hidden="true">
                    {line}
                  </span>
                  <code className="cx-reading-text">{text || " "}</code>
                  {here.length > 0 && (
                    <aside className="cx-reading-notes" aria-label={`Notes on line ${line}`}>
                      {here.map((n) => (
                        <div key={n.id} className="cx-reading-note">
                          <p className="cx-faint">
                            Line {line} · {n.author ?? (n.author_kind === "agent" ? "an agent" : "someone")}
                          </p>
                          <p>{n.body}</p>
                        </div>
                      ))}
                    </aside>
                  )}
                </li>
              );
            })}
          </ol>
        </div>
      )}
      {source.data?.stale && <p className="cx-faint">The file changed since it was indexed: lines may be off.</p>}
      <p className="cx-reading-legend cx-faint">
        <span>
          <span className="cx-reading-mark cx-reading-covered" /> covered
        </span>
        <span>
          <span className="cx-reading-mark cx-reading-failing" /> failing test runs here
        </span>
        <span>
          <span className="cx-reading-mark cx-reading-missed" /> not covered
        </span>
        {measured.length === 0 && tests.data && <span>No linked test has measured coverage yet.</span>}
        <Link to="/explorer" search={{ symbol: s.id, tab: "notes" }}>
          Add a note
        </Link>
      </p>
    </article>
  );
}
