import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { must, useApi } from "../../api.tsx";
import type { Edge } from "../../model.ts";
import { testName } from "../testRow.tsx";
import { noTestsText, useTestsFound } from "../testsFound.ts";
import { nameOf, num } from "../words.ts";
import { carry, useCarried } from "./carry.ts";
import { DisputedNote, hiddenCalls } from "./disputed.tsx";
import { ConfidenceLegend, Evidence } from "./Evidence.tsx";
import { disputedParam, type Filters, passes, showsSymbol } from "./FocusFilters.tsx";
import { KindTag } from "./KindTag.tsx";
import { useLinkedTests } from "./SymbolInspector.tsx";

type LinkedTest = components["schemas"]["LinkedTestOut"];

/** Cards shown in each list before "Show N more". */
export const CARDS_SHOWN = 8;

/** What tells one card's symbol from another's: its id, or for a test with no symbol of its own (a C++
 * CTest case, which has no id to focus) its file and name. */
export function cardKey(e: Edge): string {
  return e.other_id || `${e.other_path}\u0000${e.other_name}`;
}

/** The edges of one list, once each: a symbol called on two lines gets a card per line, a test once. */
export function cardsOf(edges: Edge[], kinds: string[], filters: Filters, once = false): Edge[] {
  const seen = new Set<string>();
  return edges.filter((e) => {
    if (!kinds.includes(e.kind) || !passes(filters, e.kind, e.confidence)) return false;
    if (!showsSymbol(filters, e.other_kind, e.other_id)) return false;
    const key = once ? cardKey(e) : `${cardKey(e)}:${e.line ?? ""}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** A linked test (GET /tests/for, as the inspector's Tests tab lists them) as a card: a `covers` card when
 * a coverage run links it, else a `tests` card; found by coverage, else by
 * following what the test calls, else by name. A test
 * with no symbol of its own (a C++ CTest case) has no symbol to focus. */
export function testCard(t: LinkedTest): Edge {
  const how = t.link_types.includes("coverage") ? "coverage" : t.link_types.includes("static") ? "static" : "naming";
  return {
    other_id: t.symbol_id ?? "",
    other_name: testName(t).name,
    other_path: t.file ?? "",
    other_kind: "test",
    other_parent: null,
    kind: how === "coverage" ? "covers" : "tests",
    confidence: t.link_confidence,
    resolver: how,
    line: null,
    args: null,
    disputed: false,
  };
}

function Card({ edge: e, onSelect }: { edge: Edge; onSelect: (id: string) => void }) {
  return (
    <li>
      {/* Named by what it shows (2.5.3): kind, name, file, line, arguments and confidence. */}
      <button
        type="button"
        className="cx-callcard"
        disabled={!e.other_id}
        onClick={(click) => {
          carry(e.other_id, click.currentTarget);
          onSelect(e.other_id);
        }}
      >
        <span className="cx-callcard-name">
          <KindTag kind={e.other_kind} /> <span className="cx-mono">{e.other_name}</span>
        </span>{" "}
        <span className="cx-faint cx-callcard-path">{e.other_path}</span>{" "}
        {e.line != null && (
          <span className="cx-faint cx-mono cx-callcard-call" title={e.args ?? undefined}>
            line {e.line}
            {e.args ? ` · ${e.args}` : ""}
          </span>
        )}{" "}
        <Evidence confidence={e.confidence} resolver={e.resolver} disputed={e.disputed} />
      </button>
    </li>
  );
}

/** What the index could not follow, under a call list: an empty or short list is then not the whole
 * answer. */
export function unfollowedNote(count: number, direction: "in" | "out", name: string): string | undefined {
  if (count <= 0) return undefined;
  const calls = count === 1 ? "1 call" : `${num(count)} calls`;
  return direction === "in"
    ? `${calls} named ${name} could not be followed; some may call it.`
    : `${calls} it makes ${count === 1 ? "is" : "are"} not listed: the code alone does not say what ${count === 1 ? "it reaches" : "they reach"}. Often these are methods of lists, strings and other values.`;
}

function CardList({
  label,
  note,
  edges,
  empty,
  unfollowed,
  hidden = 0,
  direction,
  onSelect,
}: {
  label: string;
  note?: string;
  edges: Edge[];
  empty: string;
  unfollowed?: string;
  /** Disputed calls this list leaves out. */
  hidden?: number;
  direction?: "in" | "out";
  onSelect: (id: string) => void;
}) {
  const [all, setAll] = useState(false);
  const shown = all ? edges : edges.slice(0, CARDS_SHOWN);
  return (
    <section className="cx-cardlist" aria-label={`${label} · ${num(edges.length)}`}>
      <h3 className="cx-rel-head">
        {label} <span className="cx-faint">· {num(edges.length)}</span>
        {note && <span className="cx-faint"> · {note}</span>}
      </h3>
      {edges.length === 0 ? (
        <p className="cx-faint">{empty}</p>
      ) : (
        <ul className="cx-cardlist-items">
          {shown.map((e) => (
            <Card key={`${e.kind}:${cardKey(e)}:${e.line ?? ""}`} edge={e} onSelect={onSelect} />
          ))}
        </ul>
      )}
      {edges.length > shown.length && (
        <button type="button" className="cx-link" onClick={() => setAll(true)}>
          Show {num(edges.length - shown.length)} more
        </button>
      )}
      {unfollowed && <p className={direction === "in" ? "cx-warn-note" : "cx-faint"}>{unfollowed}</p>}
      <DisputedNote count={hidden} direction={direction} />
    </section>
  );
}

/** The Explorer's Function zoom level (spec: Zoom levels and edges): one symbol with what calls it on the
 * left, what it calls on the right, and the values it reads and the tests that cover it below it. Every
 * card names its file; call cards show the line of the call and the arguments it passes. A card click
 * focuses that symbol. The lists read the same symbol detail as the inspector, under the same filters. */
export function CallCards({
  ws,
  id,
  filters,
  onSelect,
}: {
  ws: string;
  id: string;
  filters: Filters;
  onSelect: (id: string) => void;
}) {
  const api = useApi();
  const disputed = disputedParam(filters);
  const detail = useQuery({
    queryKey: ["symbol", ws, id, disputed],
    placeholderData: (previous, query) => (query?.queryKey[2] === id ? previous : undefined),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id, ...disputed } } })).data),
  });
  // The tests that cover it are the ones the inspector's Tests tab lists, so the two always agree (tutorial
  // run: "Covered by 0" beside "Tests 2").
  const linked = useLinkedTests(ws, id);
  const found = useTestsFound(ws);
  const middle = useRef<HTMLDivElement>(null);
  useCarried(detail.data?.id, middle);
  if (detail.isError) return <p className="cx-empty">Could not load this symbol. {detail.error.message}</p>;
  const s = detail.data;
  if (!s) return <p className="cx-faint cx-wait">Loading.</p>;
  const { calls_in: inN, calls_out: outN } = s.unfollowed ?? { calls_in: 0, calls_out: 0 }; // an older server has none
  const hiddenIn = hiddenCalls(s, filters, "in");
  const hiddenOut = hiddenCalls(s, filters, "out");
  // A list the filters emptied is not one with nothing in it: with calls off in Edges, disputed ones count too.
  const callsOff = !filters.kinds.includes("calls");
  const filtered = (edges: Edge[], disputed: number | undefined) =>
    edges.some((e) => e.kind === "calls") || (callsOff && (disputed ?? 0) > 0);
  const callers = cardsOf(s.callers, ["calls"], filters);
  const callees = cardsOf(s.callees, ["calls"], filters);
  // A function read by name is handed on, to be called later: no caller, but why it runs (ADR-87). A property
  // runs right where it is read.
  const runs = s.kind === "function" || s.kind === "method";
  const handed = runs ? cardsOf(s.callers, ["reads"], filters, true) : [];
  const reads = cardsOf(s.callees, ["reads", "writes"], filters, true);
  const tests = cardsOf((linked.data ?? []).map(testCard), ["tests", "covers"], filters, true);
  return (
    <section className="cx-level" aria-label="Function level">
      <div className="cx-callcards">
        <CardList
          label="Called by"
          edges={callers}
          empty={
            filtered(s.callers, s.disputed?.calls_in)
              ? "The filters hide its callers."
              : hiddenIn > 0
                ? "No confirmed caller."
                : inN > 0
                  ? "No caller found."
                  : "Nothing calls it."
          }
          unfollowed={unfollowedNote(inN, "in", s.name)}
          hidden={hiddenIn}
          direction="in"
          onSelect={onSelect}
        />
        <div className="cx-callcards-mid">
          <div ref={middle} className="cx-callcard cx-callcard-root" aria-current="true">
            <span className="cx-callcard-name">
              <KindTag kind={s.kind} /> <strong className="cx-mono">{nameOf(s)}</strong>
            </span>
            <span className="cx-faint cx-callcard-path">
              {s.path}:{s.start_line}
            </span>
            {s.signature && <span className="cx-mono cx-callcard-call">{s.signature}</span>}
          </div>
          {handed.length > 0 && (
            <CardList
              label={s.getter ? "Read by" : "Handed on by"}
              note={
                s.getter
                  ? "only reads through self in its own class, and as an argument of a call, are found"
                  : undefined
              }
              edges={handed}
              empty=""
              onSelect={onSelect}
            />
          )}
          <CardList label="Reads" edges={reads} empty="It reads no constant or variable." onSelect={onSelect} />
          <CardList
            label="Covered by"
            edges={tests}
            empty={noTestsText(s.is_test, found, "No test is linked to it.")}
            onSelect={onSelect}
          />
        </div>
        <CardList
          label="Calls"
          note="the line and the arguments it passes"
          edges={callees}
          empty={
            filtered(s.callees, s.disputed?.calls_out)
              ? "The filters hide what it calls."
              : hiddenOut > 0
                ? "No confirmed call into the project."
                : outN > 0
                  ? "No call was followed into the project."
                  : "It calls nothing in the project."
          }
          unfollowed={unfollowedNote(outN, "out", s.name)}
          hidden={hiddenOut}
          direction="out"
          onSelect={onSelect}
        />
      </div>
      <ConfidenceLegend items={[...callers, ...callees, ...reads, ...tests]} />
    </section>
  );
}
