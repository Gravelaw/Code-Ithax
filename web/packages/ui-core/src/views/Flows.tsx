import { ApiError, type components } from "@codeithax/api-client";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import "./notes/notes.css";
import { DisputedNote, useHiddenCalls } from "./explorer/disputed.tsx";
import { disputedParam, type Filters } from "./explorer/FocusFilters.tsx";
import { useClearPlace, useFilesSide, useFollow } from "./files/FilesPane.tsx";
import { useFolderHint } from "./folderHint.ts";
import { Panes } from "./Panes.tsx";
import { Segmented } from "./Segmented.tsx";

export type Entry = components["schemas"]["EntryOut"];
export type Flow = components["schemas"]["FlowOut"];
type Page = components["schemas"]["EntriesOut"];

const route = getRouteApi("/flows");

/** Entry point kinds as the server names them (ADR-51), in words. */
const KINDS = [
  ["", "All"],
  ["main", "Mains"],
  ["cli", "Commands"],
  ["route", "HTTP routes"],
  ["test", "Tests"],
] as const;
const KIND_WORD: Record<string, string> = { main: "main", cli: "command", route: "route", test: "test" };
const PAGE = 100;

const KIND_WORDS: [string, string, string][] = [
  ["main", "main", "mains"],
  ["cli", "command", "commands"],
  ["route", "route", "routes"],
  ["test", "test", "tests"],
];

/** ": 9 mains, 87 routes, 891 tests", from the counts of each kind (test fixtures are listed last). */
export function kindWords(byKind: Record<string, number> | undefined): string {
  const parts = KIND_WORDS.filter(([k]) => (byKind?.[k] ?? 0) > 0).map(
    ([k, one, many]) => `${byKind?.[k]} ${byKind?.[k] === 1 ? one : many}`,
  );
  return parts.length > 1 ? `: ${parts.join(", ")}` : "";
}

/** One symbol can be several entry points (two routes on one view), each declared at its own line. */
export const entryKey = (e: Entry) =>
  `${e.id}|${e.declared_at ? `${e.declared_at.path}:${e.declared_at.line}` : ""}|${e.detail ?? ""}`;

/** The steps a flow reaches only because their function was handed on by name (`call(services.list_tests)`):
 * what receives it calls it later (ADR-87). */
export function handedOn(flow: Flow): Set<string> {
  const called = new Set(flow.edges.filter((e) => !e.passed).map((e) => e.dst));
  called.add(flow.entry.id); // the flow starts there, whoever hands it on (`schedule(tick)` in tick)
  return new Set(flow.edges.filter((e) => e.passed && !called.has(e.dst)).map((e) => e.dst));
}

/** The flow from one entry point, a few calls deep, each step marked when a test's coverage ran it. */
export function FlowView({
  ws,
  entry,
  step,
  onStep,
}: {
  ws: string;
  entry: string;
  /** The step picked (the Flows screen keeps it, so Files can show it as picked). */
  step?: string;
  onStep: (id: string) => void;
}) {
  const api = useApi();
  const navigate = useNavigate();
  const [depth, setDepth] = useState(3);
  const trace = useQuery({
    queryKey: ["flow-trace", ws, entry, depth],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/flows/trace", { params: { path: { ws }, query: { entry, depth } } })).data),
  });
  const flow = trace.data?.flows[0];
  const passed = flow ? handedOn(flow) : new Set<string>();
  return (
    <section aria-label="Flow">
      <label className="cx-field-label">
        Calls deep
        <select className="cx-input" value={depth} onChange={(e) => setDepth(Number(e.target.value))}>
          {[1, 2, 3, 4, 5].map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
      </label>
      {trace.isError &&
        (trace.error instanceof ApiError && trace.error.problem.status === 404 ? (
          <p className="cx-empty">This entry point is no longer in the index.</p>
        ) : (
          <p className="cx-empty">Could not trace the flow. {trace.error.message}</p>
        ))}
      {trace.data && !flow && <p className="cx-empty">No flow starts at this entry point.</p>}
      {flow && (
        <>
          <p>
            <span className="cx-tag">{KIND_WORD[flow.entry.kind] ?? flow.entry.kind}</span>{" "}
            <span className="cx-mono">{flow.entry.name}</span>
            <span className="cx-faint">
              {" "}
              · {flow.entry.framework}
              {flow.entry.detail ? ` · ${flow.entry.detail}` : ""}
            </span>
          </p>
          <p className="cx-faint">
            {flow.confirmed
              ? `Every step was run by a test (${flow.confirmed_steps} of ${flow.steps.length}).`
              : `${flow.confirmed_steps} of ${flow.steps.length} steps run by a test.`}
            {trace.data?.truncated ? " Cut at 2,000 steps: lower the depth to see a whole flow." : ""}
          </p>
          <p className="cx-faint">
            Click a step to find its file in Files; double-click it to open it in the Explorer.
            {passed.size > 0 && " “Handed on by name”: the function is given to another one, which calls it later."}
          </p>
          <ol className="cx-rel-list" aria-label="Steps">
            {flow.steps.map((s) => (
              <li key={s.id} style={{ paddingLeft: `calc(${s.depth} * var(--space-3))` }}>
                <button
                  type="button"
                  className="cx-edge-row"
                  aria-pressed={s.id === step}
                  title={`${s.id}\nDouble-click or Enter opens it in the Explorer.`}
                  onClick={() => onStep(s.id)}
                  onDoubleClick={() => navigate({ to: "/explorer", search: { symbol: s.id } })}
                  onKeyDown={(e) => {
                    if (e.key !== "Enter") return;
                    e.preventDefault();
                    navigate({ to: "/explorer", search: { symbol: s.id } });
                  }}
                >
                  <span className="cx-kind-tag">{s.kind}</span> <span className="cx-mono">{s.name}</span>{" "}
                  <span className="cx-faint">{s.path}</span>{" "}
                  {passed.has(s.id) && <span className="cx-tag">Handed on by name</span>}
                  {passed.has(s.id) && " "}
                  {s.covered ? (
                    <span className="cx-tag">Run by a test</span>
                  ) : (
                    <span className="cx-faint">not run</span>
                  )}
                </button>
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}

/** The flows that reach one symbol (ADPT-02, ADR-51): one per entry point among its callers within a few
 * calls, each the shortest call path, mains first. Each flow opens on the Flows screen. Of the filters only
 * "disputed" counts here: a flow is made of calls of medium confidence or more, or of every call with it on. */
export function SymbolFlows({ ws, id, filters }: { ws: string; id: string; filters: Filters }) {
  const api = useApi();
  const navigate = useNavigate();
  const [depth, setDepth] = useState(3);
  const disputed = "include_disputed" in disputedParam(filters);
  const query = { id, depth, ...(disputed ? { include_disputed: true, min_confidence: "low" } : {}) };
  const trace = useQuery({
    queryKey: ["flow-trace", ws, { through: id }, depth, disputed],
    queryFn: async () => must((await api.GET("/api/v1/ws/{ws}/flows/trace", { params: { path: { ws }, query } })).data),
  });
  const hidden = useHiddenCalls(ws, id, { ...filters, kinds: ["calls"] });
  const flows = trace.data?.flows ?? [];
  return (
    <section aria-label="Flows through this symbol">
      <label className="cx-field-label">
        Calls deep
        <select className="cx-input" value={depth} onChange={(e) => setDepth(Number(e.target.value))}>
          {[1, 2, 3, 4, 5].map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
      </label>
      {trace.isError && <p className="cx-empty">Could not find the flows. {trace.error.message}</p>}
      {trace.data && flows.length === 0 && (
        <p className="cx-empty">
          {`No ${hidden > 0 ? "confirmed flow from an entry point" : "entry point"} reaches this symbol within ${depth} ${depth === 1 ? "call" : "calls"}.`}
        </p>
      )}
      {trace.data && <DisputedNote count={hidden} />}
      {trace.data?.truncated && <p className="cx-faint">Not every flow is shown: lower the depth to see fewer.</p>}
      <ul className="cx-rel-list" aria-label="Flows">
        {flows.map((f) => {
          const calls = f.steps.length - 1;
          const [one, many] = f.edges.some((e) => e.passed) ? ["step", "steps"] : ["call", "calls"];
          // One symbol can be several entry points (two routes on one view): the detail tells them apart.
          return (
            <li key={entryKey(f.entry)}>
              <button
                type="button"
                className="cx-edge-row"
                title={f.steps.map((s) => s.name).join(" → ")}
                onClick={() => navigate({ to: "/flows", search: { entry: f.entry.id } })}
              >
                <span className="cx-tag">{KIND_WORD[f.entry.kind] ?? f.entry.kind}</span>{" "}
                <span className="cx-mono">{f.entry.name}</span>{" "}
                <span className="cx-faint">
                  {f.entry.detail ? `${f.entry.detail} · ` : ""}
                  {calls === 0 ? "is the entry point" : `${calls} ${calls === 1 ? one : many} away`}
                  {f.confirmed ? " · run by a test" : ""}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** Entry points of execution flows (ADPT-02, ADR-51; Screens.md "Flows"): mains, commands, HTTP routes and
 * tests, by kind and folder or file. The inspector traces the selected one; `?entry=<id>` selects it. Filters
 * start again when the workspace changes. */
export function FlowsScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const hint = useFolderHint(ws);
  const navigate = useNavigate();
  const selected = route.useSearch().entry;
  const [kind, setKind] = useState<(typeof KINDS)[number][0]>("");
  const [draft, setDraft] = useState("");
  const [prefix, setPrefix] = useState("");
  const [filtersOf, setFiltersOf] = useState(ws);
  if (filtersOf !== ws) {
    setFiltersOf(ws);
    setKind("");
    setDraft("");
    setPrefix("");
  }
  // Pages by offset, since the server lists at most 1000 at a time.
  const entries = useInfiniteQuery({
    queryKey: ["flows", ws, kind, prefix],
    enabled: Boolean(ws),
    initialPageParam: 0,
    getNextPageParam: (last: Page, all: Page[]) => {
      const loaded = all.reduce((n, p) => n + p.entries.length, 0);
      return loaded < last.total && last.entries.length > 0 ? loaded : undefined;
    },
    queryFn: async ({ pageParam }: { pageParam: number }): Promise<Page> =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/flows", {
            params: { path: { ws }, query: { kind, prefix, limit: PAGE, offset: pageParam } },
          })
        ).data,
      ),
  });
  const items = entries.data?.pages.flatMap((p) => p.entries) ?? [];
  // One handler can be registered many times (a test server per test): each row then says where it was
  // registered, or the rows read as one entry repeated.
  const seenIds = new Map<string, number>();
  for (const e of items) seenIds.set(e.id, (seenIds.get(e.id) ?? 0) + 1);
  const total = entries.data?.pages[0]?.total ?? 0;
  // Files beside the list: it opens to the selected entry point while Sync is on, and a folder or file
  // picked there lists the entry points in it.
  // The step picked in the flow: Files opens to it while Sync is on; a double click or Enter opens it in
  // the Explorer. Another entry point starts with none.
  const [step, setStep] = useState<{ entry?: string; id?: string }>({});
  const picked = step.entry === selected ? step.id : undefined;
  useFollow(ws, picked ? { symbol: picked } : selected ? { symbol: selected } : undefined);
  const clearPlace = useClearPlace();
  const side = useFilesSide(ws, {
    selected: picked ?? selected,
    onPath: (p) => {
      setDraft(p.path);
      setPrefix(p.path);
    },
  });
  return (
    <Panes
      picked={selected}
      title="Flows"
      side={side}
      meta={entries.data ? `${total} entry points${kindWords(entries.data.pages[0]?.by_kind)}` : undefined}
      // No inspector until an entry point is selected: an empty one only took room from the list.
      inspector={
        ws && selected ? (
          <FlowView
            key={selected}
            ws={ws}
            entry={selected}
            step={picked}
            onStep={(id) => setStep({ entry: selected, id })}
          />
        ) : undefined
      }
    >
      <p className="cx-intro">Where the code starts running. Select an entry point to follow the calls it makes.</p>
      <div className="cx-note-filters">
        <Segmented<(typeof KINDS)[number][0]> label="Kind" value={kind} options={KINDS} onChange={setKind} />
        <form
          className="cx-note-fields"
          onSubmit={(e) => {
            e.preventDefault();
            if (draft.trim() !== prefix) clearPlace(); // typed over: the row picked in Files no longer filters
            setPrefix(draft.trim());
          }}
        >
          <label className="cx-field-label">
            Folder or file
            <input className="cx-input" value={draft} placeholder={hint} onChange={(e) => setDraft(e.target.value)} />
          </label>
          <Button type="submit" className="cx-button">
            Filter
          </Button>
        </form>
      </div>
      {entries.isError && <p className="cx-empty">Could not load the entry points. {entries.error.message}</p>}
      {entries.data && items.length === 0 && (
        <p className="cx-empty">
          No entry points match. They are found when the project is indexed: mains, commands, HTTP routes and tests.
        </p>
      )}
      <ul className="cx-rel-list" aria-label="Entry points">
        {items.map((e) => (
          <li key={entryKey(e)}>
            <button
              type="button"
              className="cx-edge-row"
              aria-current={e.id === selected ? "true" : undefined}
              onClick={() => navigate({ to: "/flows", resetScroll: false, search: { entry: e.id } })}
            >
              <span className="cx-tag">{KIND_WORD[e.kind] ?? e.kind}</span> <span className="cx-mono">{e.name}</span>{" "}
              <span className="cx-faint">
                {e.detail ? `${e.detail} · ` : ""}
                {(seenIds.get(e.id) ?? 0) > 1 && e.declared_at
                  ? `registered at ${e.declared_at.path}:${e.declared_at.line}`
                  : `${e.path}:${e.line}`}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {entries.hasNextPage && (
        <Button
          className="cx-button"
          isDisabled={entries.isFetchingNextPage}
          onPress={() => void entries.fetchNextPage()}
        >
          {`Show more (${items.length} of ${total})`}
        </Button>
      )}
    </Panes>
  );
}
