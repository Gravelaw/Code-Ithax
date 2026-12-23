import { ApiError } from "@codeithax/api-client";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Button, Menu, MenuItem, MenuTrigger, Popover, Tab, TabList, TabPanel, Tabs } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { type Edge, RELATIONS, type SymbolDetail } from "../../model.ts";
import { useTrail } from "../../trail.ts";
import { BookmarkButton } from "../bookmarks/BookmarkParts.tsx";
import { SymbolFlows } from "../Flows.tsx";
import { type Mark, NoteMark, useNoteMarks } from "../notes/marks.tsx";
import { SymbolNotes, useNotes } from "../notes/NoteParts.tsx";
import { SyntaxText } from "../Syntax.tsx";
import { StyleLabel, StylePanel, useNodeStyles } from "../styles/NodeStyles.tsx";
import { highlight, langOf, type Tok } from "../syntax.ts";
import { StatusDot, testName } from "../Tests.tsx";
import { noTestsText, useTestsFound } from "../testsFound.ts";
import { CallSuggestions } from "./CallSuggestions.tsx";
import { CallTree } from "./CallTree.tsx";
import { DisputedNote, hiddenCalls } from "./disputed.tsx";
import { ConfidenceLegend, Evidence } from "./Evidence.tsx";
import { disputedParam, type Filters, isNarrowed, passes, showsSymbol } from "./FocusFilters.tsx";
import { History } from "./History.tsx";
import { KindTag } from "./KindTag.tsx";
import { LspCheck } from "./LspCheck.tsx";
import { OpenInEditor } from "./OpenInEditor.tsx";
import { References } from "./References.tsx";
import { RunPanel } from "./RunPanel.tsx";
import { runnable } from "./runnable.ts";

function EdgeRow({ edge, showKind, onSelect }: { edge: Edge; showKind: boolean; onSelect: (id: string) => void }) {
  return (
    <li>
      <button type="button" className="cx-edge-row" onClick={() => onSelect(edge.other_id)}>
        <span className="cx-mono">{edge.other_name}</span>
        <span className="cx-faint">
          {edge.other_path}
          {edge.line ? `:${edge.line}` : ""}
        </span>
        <Evidence
          confidence={edge.confidence}
          resolver={edge.resolver}
          disputed={edge.disputed}
          {...(showKind ? { kind: edge.kind } : {})}
        />
      </button>
    </li>
  );
}

/** Whether Relations lists an edge: Edges and Confidence by the edge; Symbols, Language and Tests by the
 * symbol at its other end. */
const relationShown = (filters: Filters) => (e: Edge) =>
  passes(filters, e.kind, e.confidence) && showsSymbol(filters, e.other_kind, e.other_id);

/** The groups Relations lists under these filters, in reading order, empty ones left out. */
function relationGroups(detail: SymbolDetail, filters: Filters) {
  const shown = relationShown(filters);
  const callers = detail.callers.filter(shown);
  const callees = detail.callees.filter(shown);
  const grouped = RELATIONS.map((g) => ({
    ...g,
    edges: (g.dir === "in" ? callers : callees).filter((e) => g.kinds.includes(e.kind)),
  }));
  // Kinds no group names (contains is shown by nesting, not listed) still appear, under Other.
  const known = new Set(RELATIONS.flatMap((g) => g.kinds).concat("contains"));
  const other = [
    ...callers.filter((e) => !known.has(e.kind)).map((e) => ({ ...e, kind: `${e.kind} (in)` })),
    ...callees.filter((e) => !known.has(e.kind)).map((e) => ({ ...e, kind: `${e.kind} (out)` })),
  ];
  return [...grouped, { label: "Other", edges: other }].filter((g) => g.edges.length > 0);
}

/** How many rows Relations lists under these filters: the Relations tab's count. */
export const relationCount = (s: SymbolDetail, filters: Filters) =>
  relationGroups(s, filters).reduce((n, g) => n + g.edges.length, 0);

function Relations({
  detail,
  filters,
  onSelect,
}: {
  detail: SymbolDetail;
  filters: Filters;
  onSelect: (id: string) => void;
}) {
  const groups = relationGroups(detail, filters);
  // Each group folds to its heading and count (Screens.md "Explorer": Sections); all start open.
  const [closed, setClosed] = useState(new Set<string>());
  const flip = (label: string) =>
    setClosed((c) => {
      const next = new Set(c);
      if (!next.delete(label)) next.add(label);
      return next;
    });
  // Said beside a list too: a test or an import alone would read as "nothing calls it".
  const doubted = (
    <>
      <DisputedNote count={hiddenCalls(detail, filters, "in")} direction="in" />
      <DisputedNote count={hiddenCalls(detail, filters, "out")} direction="out" />
    </>
  );
  if (groups.length === 0)
    return (
      <>
        <p className="cx-empty">
          {isNarrowed(filters)
            ? "No relations match these filters. Clear filters to see them all."
            : "No confirmed relations found by the index yet."}
        </p>
        {doubted}
      </>
    );
  return (
    <>
      {groups.map((g) => (
        <section key={g.label} className="cx-rel" aria-label={g.label}>
          <h3 className="cx-rel-head">
            <button
              type="button"
              className="cx-rel-fold"
              aria-expanded={!closed.has(g.label)}
              onClick={() => flip(g.label)}
            >
              <span aria-hidden="true">{closed.has(g.label) ? "▸" : "▾"}</span> {g.label}{" "}
              <span className="cx-faint cx-rel-count">{g.edges.length}</span>
            </button>
          </h3>
          {!closed.has(g.label) && (
            <ul className="cx-rel-list">
              {g.edges.map((e) => (
                <EdgeRow
                  key={`${e.kind}:${e.other_id}:${e.line ?? ""}`}
                  edge={e}
                  showKind={g.label === "Other"}
                  onSelect={onSelect}
                />
              ))}
            </ul>
          )}
        </section>
      ))}
      {doubted}
      <ConfidenceLegend items={groups.flatMap((g) => g.edges)} />
    </>
  );
}

// Names start with a letter or _, never right after a letter, digit or _ (so not inside 0x1f or 1e10).
export const IDENT = /(?<![\p{L}\p{M}\p{N}_])[\p{L}_][\p{L}\p{M}\p{N}_]*/gu;

/** A source line with each identifier clickable: a click asks the server what the name refers to. */
function SourceLine({ toks = [], onName }: { toks: Tok[] | undefined; onName: (column: number) => void }) {
  // Where each token starts in the line, in characters, for the columns of the names in its plain runs.
  const starts: number[] = [];
  let width = 0;
  for (const t of toks) {
    starts.push(width);
    width += Array.from(t.t).length;
  }
  return (
    <SyntaxText toks={toks} plain={(text, i) => <Names key={i} text={text} from={starts[i] ?? 0} onName={onName} />} />
  );
}

/** A run of code whose names go to their definition; `from` is the run's first column, 0-based. */
function Names({ text, from, onName }: { text: string; from: number; onName: (column: number) => void }) {
  const parts: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(IDENT)) {
    const at = m.index ?? 0;
    if (at > last) parts.push(text.slice(last, at));
    // The server counts columns in characters, 1-based; Array.from counts code points, not UTF-16 units.
    const column = from + Array.from(text.slice(0, at)).length + 1;
    parts.push(
      // Out of the Tab order: every name in a block would be a stop. Keyboard users get the same
      // targets from the Relations and References lists.
      <button key={at} type="button" tabIndex={-1} className="cx-ident" onClick={() => onName(column)}>
        {m[0]}
      </button>,
    );
    last = at + m[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return <>{parts}</>;
}

/** The symbol's own lines from the file (GET /source), numbered as in the editor. */
function SourceView({ ws, symbol, onSelect }: { ws: string; symbol: SymbolDetail; onSelect: (id: string) => void }) {
  const api = useApi();
  const [note, setNote] = useState<string>();
  const latest = useRef(0);
  const goTo = useMutation({
    mutationFn: async ({ line, column }: { line: number; column: number; click: number }) =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/definition", {
            params: { path: { ws }, query: { path: symbol.path, line, column } },
          })
        ).data,
      ),
    onSuccess: (d, vars) => {
      if (vars.click !== latest.current) return; // a later click has been made since
      if (d.symbol && d.symbol.id !== symbol.id && d.match !== "none") {
        setNote(undefined);
        onSelect(d.symbol.id);
      } else if (d.symbol) {
        // Resolved to this same symbol: its own name, or a recursive call.
        setNote(
          d.match === "reference" ? `${d.name} calls this symbol itself.` : `${d.name ?? "This"} is defined here.`,
        );
      } else if (d.match === "reference") {
        setNote(`${d.name} is ${d.how === "external" ? "from a library" : "not resolved by the index"}.`);
      } else if (d.match === "definition") {
        setNote(`${d.name ?? "This"} is defined here.`);
      } else {
        setNote(d.name ? `No definition found for ${d.name}.` : undefined);
      }
    },
    onError: (e, vars) => {
      if (vars.click === latest.current) setNote(`Could not look up that name. ${e.message}`);
    },
  });
  const source = useQuery({
    queryKey: ["source", ws, symbol.path, symbol.start_line, symbol.end_line],
    queryFn: async () => {
      const query = { path: symbol.path, start: symbol.start_line, end: symbol.end_line };
      return must((await api.GET("/api/v1/ws/{ws}/source", { params: { path: { ws }, query } })).data);
    },
  });
  // Note markers (NOTE-05) on the first line of this symbol and of each symbol in it with open notes;
  // the file's outline says where those start, and is read only when the file has notes.
  const marks = useNoteMarks(ws);
  const outline = useQuery({
    queryKey: ["outline", ws, symbol.path],
    enabled: marks.paths.has(symbol.path),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/outline", { params: { path: { ws }, query: { path: symbol.path } } })).data),
  });
  const lineMarks = new Map<number, Mark>();
  // Symbols that start on one line share its marker, their counts added.
  const put = (line: number, m: Mark) => {
    const was = lineMarks.get(line);
    lineMarks.set(line, was ? { open: was.open + m.open, review: was.review + m.review } : m);
  };
  for (const s of (outline.data?.items ?? []).flatMap((i) => [i, ...i.children])) {
    const m = marks.heads.get(s.id);
    if (m && s.id !== symbol.id) put(s.start_line, m);
  }
  const own = marks.heads.get(symbol.id);
  if (own) put(symbol.start_line, own);
  // Notes on inner blocks sit at the block's first line (ADR-49).
  for (const [line, m] of marks.blockLines.get(symbol.path) ?? []) {
    if (line >= symbol.start_line && line <= symbol.end_line) put(line, m);
  }
  if (source.isError) {
    return (
      <>
        {symbol.signature && <pre className="cx-code">{symbol.signature}</pre>}
        <p className="cx-empty">Could not load the source. {source.error.message}</p>
      </>
    );
  }
  if (!source.data) return <p className="cx-empty">Loading the source.</p>;
  const src = source.data;
  const toks = highlight(src.lines, langOf(symbol.path));
  const numbered = src.lines.map((text, i) => ({ n: src.start_line + i, text, toks: toks[i] }));
  return (
    <>
      {src.stale && (
        <p className="cx-banner" role="status">
          This file changed on disk since it was indexed, so lines may be off. Re-index to update it.
        </p>
      )}
      <figure className="cx-figure" aria-label={`${symbol.path}, lines ${src.start_line} to ${src.end_line}`}>
        {/* biome-ignore lint/a11y/noNoninteractiveTabindex: a box that scrolls takes focus, so keys scroll it (2.1.1) */}
        <pre className="cx-code cx-source" tabIndex={0}>
          {numbered.map(({ n, toks: line }) => (
            <span key={n} className="cx-source-line">
              <span className="cx-source-n" aria-hidden="true">
                {n}
              </span>
              {lineMarks.size > 0 && (
                // A gutter of its own, so code keeps its indentation and copies without the markers.
                <span className="cx-source-mark">
                  <NoteMark mark={lineMarks.get(n)} />
                </span>
              )}
              <SourceLine
                toks={line}
                onName={(column) => {
                  latest.current += 1;
                  goTo.mutate({ line: n, column, click: latest.current });
                }}
              />
              {"\n"}
            </span>
          ))}
        </pre>
      </figure>
      <p className="cx-faint">Click a name to go to its definition. References lists every use.</p>
      {note && (
        <p className="cx-empty" role="status">
          {note}
        </p>
      )}
    </>
  );
}

/** A qualified name that may break after each dot, never inside a word (the header is 360 px wide). */
export function breakable(qualname: string): ReactNode[] {
  const parts = qualname.split(".");
  const out: ReactNode[] = [];
  let at = 0;
  parts.forEach((part, i) => {
    const last = i === parts.length - 1;
    out.push(last ? part : `${part}.`);
    at += part.length + 1;
    if (!last) out.push(<wbr key={at} />);
  });
  return out;
}

/** The inspector's tabs in view (Screens.md "Explorer"), which fit the default 360 px inspector with More;
 * the others are under More. */
const DAILY_TABS = ["code", "relations", "tests", "notes"];
const MORE_TABS: [string, string][] = [
  ["references", "References"],
  ["calls", "Call tree"],
  ["flows", "Flows"],
  ["run", "Run"],
  ["history", "History"],
  ["style", "Style"],
];

/** A summary longer than this may be cut by the header's three lines, so the Code tab shows the whole docstring. */
export const SUMMARY_SHOWN = 160;

/** Inline code in a docstring (reST ``x`` and `x`, Markdown `x`, with or without a role such as
 * :func:`x`) shown as code, so a reader sees the name and not the quoting marks. */
export function withCode(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let at = 0;
  for (const m of text.matchAll(/(?<!`)(?:(?::[\w.-]+)+:)?(``?)([^`\n]+?)\1(?!`)/g)) {
    if (m.index > at) out.push(text.slice(at, m.index));
    out.push(<code key={m.index}>{m[2]}</code>);
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}

/** A docstring's first paragraph, shown under the name, and the rest, shown above the code. */
export function splitDocstring(doc: string | null | undefined): [string, string] {
  const text = (doc ?? "").trim();
  const at = text.search(/\n\s*\n/);
  if (at < 0) return [text.replace(/\s+/g, " "), ""];
  return [text.slice(0, at).replace(/\s+/g, " "), text.slice(at).trim()];
}

/** An attention line when a linked test failed on its last run, opening the Tests tab. */
function FailingBanner({ ws, id, onOpen }: { ws: string; id: string; onOpen: () => void }) {
  const tests = useLinkedTests(ws, id);
  const failing = (tests.data ?? []).filter((t) => t.last_status === "failed" || t.last_status === "error").length;
  if (failing === 0) return null;
  return (
    <p className="cx-attention">
      <span>{failing === 1 ? "1 linked test" : `${failing} linked tests`} failed on the last run.</span>
      <button type="button" className="cx-button cx-ghost" onClick={onOpen}>
        Show tests
      </button>
    </p>
  );
}

export function useLinkedTests(ws: string, id: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["tests-for", ws, id],
    enabled: Boolean(id),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/tests/for", { params: { path: { ws }, query: { id } } })).data).items,
  });
}

/** The tests linked to a symbol (TEST-02, TEST-03), with each one's last result and how sure the link
 * is; a test opens on the Tests screen. */
function LinkedTests({ ws, id, isTest }: { ws: string; id: string; isTest: boolean }) {
  const navigate = useNavigate();
  const tests = useLinkedTests(ws, id);
  const found = useTestsFound(ws);
  if (tests.isError) return <p className="cx-empty">Could not load the tests. {tests.error.message}</p>;
  if (!tests.data) return <p className="cx-empty">Loading the tests.</p>;
  if (tests.data.length === 0)
    return (
      <p className="cx-empty">
        {noTestsText(isTest, found, "No test is linked to this symbol. Find tests on the Tests screen to link them.")}
      </p>
    );
  return (
    <ul className="cx-rel-list" aria-label="Linked tests">
      {tests.data.map((t) => (
        <li key={t.id}>
          <button
            type="button"
            className="cx-edge-row"
            onClick={() => navigate({ to: "/tests", search: { test: t.id } })}
          >
            <span className="cx-mono">{testName(t).name}</span>
            <StatusDot test={t} />
            <span className="cx-faint">{t.link_confidence} confidence link</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** A count after a tab's name, left out of its accessible name (the tab's list says it again). */
function TabCount({ n }: { n: number | undefined }) {
  if (!n) return null;
  return (
    <span className="cx-tab-count" aria-hidden="true">
      {n}
    </span>
  );
}

/** The selected symbol: name, then Code and Relations tabs (spec: Inspector tabs; NAV-02). */
export function SymbolInspector({
  ws,
  id,
  tab,
  filters,
  langs = [],
  onSelect,
}: {
  ws: string;
  id?: string;
  /** The tab to open on (`?tab=`), when it is one this symbol has; Code otherwise. */
  tab?: string;
  filters: Filters;
  /** The languages present in the workspace, for the References language filter. */
  langs?: string[];
  onSelect: (id: string) => void;
}) {
  const api = useApi();
  const navigate = useNavigate();
  const disputed = disputedParam(filters);
  const styles = useNodeStyles(ws);
  // The open tab: the asked one (`?tab=`) until the person picks another; a new ask opens it again, also
  // on the symbol already shown.
  const [picked, setPicked] = useState<{ asked?: string; key: string }>({ asked: tab, key: tab ?? "code" });
  if (picked.asked !== tab) setPicked({ asked: tab, key: tab ?? "code" });
  const detail = useQuery({
    queryKey: ["symbol", ws, id, disputed],
    enabled: Boolean(id),
    // Keep the symbol in view while the disputed toggle changes, not when another symbol is picked.
    placeholderData: (previous, query) => (query?.queryKey[2] === id ? previous : undefined),
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id: id ?? "", ...disputed } } }))
          .data,
      ),
  });
  // Counts on the Relations, Tests and Notes tabs, from the lists those tabs read.
  const linked = useLinkedTests(ws, id ?? "");
  const notes = useNotes(ws, { id: id ?? "" }, Boolean(id));
  const visit = useTrail((t) => t.visit);
  const show = useTrail((t) => t.show);
  // Each symbol opened here is a step of the trail the shell shows (Recent symbols, the status line), and
  // the location bar names it only while it is loaded here (not one that is gone from the index).
  useEffect(() => {
    if (detail.data) visit(ws, { id: detail.data.id, name: detail.data.qualname, path: detail.data.path });
    show(ws, detail.data?.id);
  }, [detail.data, ws, visit, show]);
  useEffect(() => () => show(ws, undefined), [ws, show]);
  if (!id) return <p className="cx-empty">Select a symbol to see its code and relations.</p>;
  if (detail.isError) {
    const gone = detail.error instanceof ApiError && detail.error.problem.status === 404;
    return (
      <p className="cx-empty">
        {gone
          ? "This symbol is not in the index any more. Search again."
          : "Could not load this symbol. Reload to try again."}
      </p>
    );
  }
  if (!detail.data) return <p className="cx-empty">Loading.</p>;
  const s = detail.data;
  const [summary, more] = splitDocstring(s.docstring);
  // A Python, JavaScript or TypeScript function or method can be called on its own (RUN-01, ADR-57,
  // ADR-59); the server refuses one it cannot reach, such as a function inside another.
  const canRun = runnable(s);
  // The daily tabs show; the rest wait under More, and one picked from there shows after them while open.
  const moreTabs = MORE_TABS.filter(([key]) => key !== "run" || canRun);
  const tabs = [...DAILY_TABS, ...moreTabs.map(([key]) => key)];
  const selected = tabs.includes(picked.key) ? picked.key : "code";
  const extra = moreTabs.find(([key]) => key === selected);
  return (
    <div className="cx-symbol">
      <header className="cx-symbol-header">
        <p className="cx-faint">
          <KindTag kind={s.kind} className="cx-tag" /> {s.path}:{s.start_line}–{s.end_line}
        </p>
        <h2 className="cx-symbol-name">
          {breakable(s.qualname)}
          <StyleLabel style={styles.get(s.id)} />
        </h2>
        {s.signature && (
          <p className="cx-symbol-sig" title={s.signature}>
            {s.signature}
          </p>
        )}
        {summary && (
          <p className="cx-symbol-summary" title={summary}>
            {withCode(summary)}
          </p>
        )}
        <FailingBanner ws={ws} id={s.id} onOpen={() => setPicked({ asked: tab, key: "tests" })} />
        <div className="cx-symbol-actions">
          <BookmarkButton key={s.id} ws={ws} id={s.id} />
          <OpenInEditor ws={ws} target={{ id: s.id }} />
          <button
            type="button"
            className="cx-button"
            onClick={() => navigate({ to: "/impact", search: { symbol: s.id } })}
          >
            Impact
          </button>
        </div>
      </header>
      <Tabs
        className="cx-tabs"
        selectedKey={selected}
        onSelectionChange={(key) => setPicked({ asked: tab, key: String(key) })}
      >
        <div className="cx-tabrow">
          <TabList aria-label="Symbol views" className="cx-tablist">
            <Tab id="code" className="cx-tab">
              Code
            </Tab>
            <Tab id="relations" className="cx-tab">
              Relations
              <TabCount n={relationCount(s, filters)} />
            </Tab>
            <Tab id="tests" className="cx-tab">
              Tests
              <TabCount n={linked.data?.length} />
            </Tab>
            <Tab id="notes" className="cx-tab">
              Notes
              <TabCount n={notes.data?.total} />
            </Tab>
            {extra && (
              <Tab key={extra[0]} id={extra[0]} className="cx-tab">
                {extra[1]}
              </Tab>
            )}
          </TabList>
          <MenuTrigger>
            <Button className="cx-tab cx-tab-more">More ▾</Button>
            <Popover className="cx-popover" placement="bottom end">
              <Menu
                aria-label="More symbol views"
                className="cx-menu"
                onAction={(key) => setPicked({ asked: tab, key: String(key) })}
              >
                {moreTabs.map(([key, label]) => (
                  <MenuItem key={key} id={key} className="cx-menu-item">
                    {label}
                  </MenuItem>
                ))}
              </Menu>
            </Popover>
          </MenuTrigger>
        </div>
        <TabPanel id="code">
          {(summary.length > SUMMARY_SHOWN ? s.docstring : more) && (
            <p className="cx-reading">{withCode(summary.length > SUMMARY_SHOWN ? (s.docstring ?? "") : more)}</p>
          )}
          <SourceView key={s.id} ws={ws} symbol={s} onSelect={onSelect} />
        </TabPanel>
        <TabPanel id="references">
          <References ws={ws} id={s.id} filters={filters} langs={langs} onSelect={onSelect} />
        </TabPanel>
        <TabPanel id="calls">
          <CallTree ws={ws} id={s.id} filters={filters} onSelect={onSelect} />
        </TabPanel>
        <TabPanel id="tests">
          <LinkedTests ws={ws} id={s.id} isTest={s.is_test} />
        </TabPanel>
        <TabPanel id="flows">
          <SymbolFlows key={s.id} ws={ws} id={s.id} filters={filters} />
        </TabPanel>
        {canRun && (
          <TabPanel id="run">
            <RunPanel key={s.id} ws={ws} id={s.id} method={s.kind === "method"} lang={s.lang} />
          </TabPanel>
        )}
        <TabPanel id="history">
          <History ws={ws} id={s.id} />
        </TabPanel>
        <TabPanel id="notes">
          <SymbolNotes key={s.id} ws={ws} id={s.id} />
        </TabPanel>
        <TabPanel id="style">
          <StylePanel ws={ws} id={s.id} />
        </TabPanel>
        <TabPanel id="relations">
          <LspCheck key={`lsp-${s.id}`} ws={ws} id={s.id} path={s.path} />
          <Relations key={s.id} detail={s} filters={filters} onSelect={onSelect} />
          <CallSuggestions key={`suggest-${s.id}`} ws={ws} id={s.id} onSelect={onSelect} />
        </TabPanel>
      </Tabs>
    </div>
  );
}
