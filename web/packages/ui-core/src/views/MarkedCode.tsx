import { useQueries, useQuery } from "@tanstack/react-query";
import { type ReactNode, useEffect, useRef } from "react";
import { must, useApi } from "../api.tsx";
import type { SymbolDetail } from "../model.ts";
import { SourceLine } from "./explorer/SourceNames.tsx";
import { SyntaxText } from "./Syntax.tsx";
import { highlight, langOf } from "./syntax.ts";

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

/** A symbol's linked tests and the coverage mark of each of its lines (Reading mode, the Explorer's Code
 * view): fresh coverage of up to COVERAGE_TESTS linked tests (`GET /tests/coverage`, stale rows left
 * out) and the statements no test reaches (`GET /tests/unreached`). */
export function useLineMarks(ws: string, id: string, s: SymbolDetail | undefined) {
  const api = useApi();
  const tests = useQuery({
    queryKey: ["tests-for", ws, id],
    enabled: Boolean(ws && id),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/tests/for", { params: { path: { ws }, query: { id } } })).data).items,
  });
  // The tests whose coverage reaches the symbol. With none, the others say whether they were measured at all.
  const reaching = (tests.data ?? []).filter((t) => t.link_types.includes("coverage"));
  const asked = (reaching.length > 0 ? reaching : (tests.data ?? [])).slice(0, COVERAGE_TESTS);
  const coverage = useQueries({
    queries: asked.map((t) => ({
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
  const covered = new Set<number>();
  const failing = new Set<number>();
  coverage.forEach((c, i) => {
    const t = asked[i];
    for (const item of c.data?.items ?? []) {
      if (item.symbol_id !== id || item.stale) continue;
      for (const l of item.lines) {
        covered.add(l);
        if (t?.last_status === "failed" || t?.last_status === "error") failing.add(l);
      }
    }
  });
  const file = s ? unreached.data?.items.find((f) => f.path === s.path) : undefined;
  // Linked tests that were never measured may well run these lines, so nothing is called not covered yet. A
  // test whose coverage reaches the symbol was measured; of the others, all must have answered to say none was.
  const answered = coverage.filter((c) => c.data?.measured).length;
  const all = asked.length === tests.data?.length && coverage.every((c) => c.isSuccess);
  const measured = reaching.length > 0 ? asked.length : answered > 0 || all ? answered : undefined;
  const known = Boolean(measured) || tests.data?.length === 0;
  const missed = new Set(known ? (file?.missing ?? []).filter((l) => s && l >= s.start_line && l <= s.end_line) : []);
  return { tests, measured, marks: lineMarks(covered, failing, missed) };
}

const TAB = 4; // tab-size in reading.css

/** A wrapped line goes on past its own indentation, so the code keeps its shape: by two characters, or to the
 * next tab stop when tabs indent it, because the browser counts tab stops from the padding. */
function hang(text: string) {
  const indent = text.match(/^\s*/)?.[0] ?? "";
  let at = 0;
  for (const c of indent) at += c === "\t" ? TAB - (at % TAB) : 1;
  at += indent.includes("\t") ? TAB - (at % TAB) : 2;
  return { paddingLeft: `${at}ch`, textIndent: `-${at}ch` };
}

/** Numbered source lines with a coverage mark beside each, and whatever `aside` puts after a line. */
export function MarkedLines({
  label,
  start,
  lines,
  marks,
  aside,
  path,
  scroll,
  pointed,
  onName,
}: {
  label: string;
  start: number;
  lines: string[];
  marks: Map<number, Mark>;
  aside?: (line: number) => ReactNode;
  /** The file, to colour the code by its language. */
  path?: string;
  /** Long lines scroll sideways instead of wrapping (no notes in the margin). */
  scroll?: boolean;
  /** Lines tinted, with the first of them scrolled to. */
  pointed?: number[] | undefined;
  /** Makes the names in the code clickable: called with the line and the 1-based column. */
  onName?: (line: number, column: number) => void;
}) {
  const toks = highlight(lines, langOf(path));
  const list = useRef<HTMLOListElement>(null);
  const first = pointed?.length ? Math.min(...pointed) : undefined;
  useEffect(() => {
    const row = first === undefined ? undefined : list.current?.querySelector<HTMLElement>(`li[value="${first}"]`);
    // Only the code's own box scrolls, not the page.
    if (row && list.current) list.current.scrollTop = row.offsetTop - list.current.clientHeight / 2;
  }, [first]);
  return (
    <ol
      ref={list}
      className={scroll ? "cx-reading-code cx-reading-scroll" : "cx-reading-code"}
      aria-label={label}
      // A box that scrolls takes focus, so the arrow keys scroll it (2.1.1).
      tabIndex={scroll ? 0 : undefined}
    >
      {lines.map((text, i) => {
        const line = start + i;
        const mark = marks.get(line);
        return (
          <li key={line} className="cx-reading-line" value={line} aria-current={pointed?.includes(line) || undefined}>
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
            <code className="cx-reading-text" style={scroll ? undefined : hang(text)}>
              {!text ? (
                " "
              ) : onName ? (
                <SourceLine toks={toks[i]} onName={(column) => onName(line, column)} />
              ) : (
                <SyntaxText toks={toks[i]} />
              )}
            </code>
            {aside?.(line)}
          </li>
        );
      })}
    </ol>
  );
}

/** What the marks mean, while any line has one, and a note when no linked test has measured coverage. */
export function MarksLegend({
  tests,
  measured,
  marked,
  children,
}: {
  tests: unknown[] | undefined;
  /** How many linked tests were measured, once known. */
  measured: number | undefined;
  /** How many lines carry a mark: with none, there are no colours to explain. */
  marked: number;
  children?: ReactNode;
}) {
  return (
    <p className="cx-reading-legend cx-faint">
      {marked > 0 && (
        <>
          <span>
            <span className="cx-reading-mark cx-reading-covered" /> covered
          </span>
          <span>
            <span className="cx-reading-mark cx-reading-failing" /> failing test runs here
          </span>
          <span>
            <span className="cx-reading-mark cx-reading-missed" /> not covered
          </span>
        </>
      )}
      {measured === 0 && tests && <span>No linked test has measured coverage yet.</span>}
      {children}
    </p>
  );
}
