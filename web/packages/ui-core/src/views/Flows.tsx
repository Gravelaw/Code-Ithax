import { ApiError, type components } from "@codeithax/api-client";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useMemo, useRef } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import { among, useAddress } from "./address.ts";
import { ENTRY_WORD, entryKey } from "./entry.ts";
import { FolderChip } from "./FolderChip.tsx";
import { useFilesSide, useFollow } from "./files/FilesPane.tsx";
import { FlowStory } from "./flows/FlowStory.tsx";
import { type Flow, type Story, storyOf } from "./flows/story.ts";
import { Panes } from "./Panes.tsx";
import { Segmented } from "./Segmented.tsx";
import { num, plural } from "./words.ts";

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
const PAGE = 100;

const KIND_WORDS = ["main", "cli", "route", "test"];

/** ": 9 mains, 87 routes, 891 tests", from the counts of each kind (test fixtures are listed last). */
export function kindWords(byKind: Record<string, number> | undefined): string {
  const parts = KIND_WORDS.filter((k) => (byKind?.[k] ?? 0) > 0).map((k) =>
    plural(byKind?.[k] ?? 0, ENTRY_WORD[k] ?? k),
  );
  return parts.length > 1 ? `: ${parts.join(", ")}` : "";
}

/** The steps a flow reaches only because their function was handed on by name (`call(services.list_tests)`):
 * what receives it calls it later (ADR-87). */
export function handedOn(flow: Flow): Set<string> {
  const called = new Set(flow.edges.filter((e) => !e.passed).map((e) => e.dst));
  called.add(flow.entry.id); // the flow starts there, whoever hands it on (`schedule(tick)` in tick)
  return new Set(flow.edges.filter((e) => e.passed && !called.has(e.dst)).map((e) => e.dst));
}

const DEPTHS = [1, 2, 3, 4, 5];
const USUAL_DEPTH = 3;

/** The flow from one entry point, a few calls deep. */
function useFlow(ws: string, entry: string | undefined, depth: number, disputed: boolean) {
  const api = useApi();
  const query = {
    entry: entry ?? "",
    depth,
    ...(disputed ? { include_disputed: true, min_confidence: "low" as const } : {}),
  };
  return useQuery({
    queryKey: ["flow-trace", ws, entry, depth, ...(disputed ? ["disputed"] : [])],
    enabled: Boolean(ws && entry),
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/flows/trace", {
            params: { path: { ws }, query },
          })
        ).data,
      ),
  });
}

/** The steps of the flow being read, in the story's order, each marked when a test's coverage ran it. */
function FlowSteps({
  trace,
  story,
  n,
  onScene,
  depth,
  onDepth,
  onSure,
}: {
  trace: ReturnType<typeof useFlow>;
  story: Story | undefined;
  /** The step shown in the main pane. */
  n: number;
  onScene: (scene: number) => void;
  depth: number;
  onDepth: (depth: number) => void;
  /** Leaves out the calls that are not confirmed, when they are in. */
  onSure?: () => void;
}) {
  const navigate = useNavigate();
  const flow = trace.data?.flows[0];
  const passed = flow ? handedOn(flow) : new Set<string>();
  return (
    <section aria-label="Flow">
      <label className="cx-field-label">
        Calls deep
        <select className="cx-input" value={depth} onChange={(e) => onDepth(Number(e.target.value))}>
          {DEPTHS.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
      </label>
      {onSure && (
        <p className="cx-faint">
          Calls that are not confirmed are followed too.{" "}
          <button type="button" className="cx-link" onClick={onSure}>
            Leave them out
          </button>
        </p>
      )}
      {flow && story && (
        <>
          <p>
            <span className="cx-tag">{ENTRY_WORD[flow.entry.kind] ?? flow.entry.kind}</span>{" "}
            <span className="cx-mono">{flow.entry.name}</span>
            <span className="cx-faint">
              {[flow.entry.framework, flow.entry.detail].filter(Boolean).map((w) => ` · ${w}`)}
            </span>
          </p>
          <p className="cx-faint">
            {flow.confirmed
              ? `Every step was run by a test (${num(flow.confirmed_steps)} of ${num(flow.steps.length)}).`
              : `${num(flow.confirmed_steps)} of ${num(flow.steps.length)} steps run by a test.`}
            {trace.data?.truncated ? " Cut at 2,000 steps: lower the depth to see a whole flow." : ""}
          </p>
          <p className="cx-faint">
            Each step is called by the one above it that is further left. Click one to read it; double-click opens it in
            the Explorer.
            {passed.size > 0 && " “Handed on by name”: the function is given to another one, which calls it later."}
          </p>
          <ol className="cx-rel-list" aria-label="Steps">
            {story.scenes.map(({ step: s, depth: inside }, i) => (
              <li key={s.id} style={{ paddingLeft: `calc(${Math.min(inside, 8)} * var(--space-3))` }}>
                <button
                  type="button"
                  className="cx-edge-row"
                  aria-current={i === n ? "step" : undefined}
                  title={s.id}
                  onClick={() => onScene(i)}
                  onDoubleClick={() => navigate({ to: "/explorer", search: { symbol: s.id } })}
                >
                  <span className="cx-faint">{num(i + 1)}</span> <span className="cx-mono">{s.name}</span>{" "}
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

/** Entry points of execution flows (ADPT-02, ADR-51; Screens.md "Flows"): mains, commands, HTTP routes and
 * tests, by kind and folder or file. The selected one (`?entry=<id>`) is read as a story in the main pane, a
 * function at a time (`?step=<id>`), with its steps in the inspector. Filters start again when the workspace changes. */
export function FlowsScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const [given, set] = useAddress(route.useSearch(), ws, ["kind", "in"]);
  const { entry: selected, in: prefix = "" } = given;
  const kind = among(
    KINDS.map(([k]) => k),
    given.kind,
    "",
  );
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
  const picked = useRef(false);
  const depth = among(DEPTHS, given.depth, USUAL_DEPTH);
  const trace = useFlow(ws, selected, depth, given.disputed === true);
  const flow = trace.data?.flows[0];
  const story = useMemo(() => flow && storyOf(flow), [flow]);
  // A step that this depth does not reach reads as the first.
  const n = Math.max(0, story?.scenes.findIndex((s) => s.step.id === given.step) ?? 0);
  const at = story?.scenes[n]?.step.id ?? selected;
  const onScene = (scene: number) => void set({ step: story?.scenes[scene]?.step.id }, true);
  useFollow(ws, at ? { symbol: at } : undefined);
  const side = useFilesSide(ws, {
    selected: at,
    within: prefix,
    // The entry points in a folder are what a click on it asks for, also while a story is open.
    onPath: (p) =>
      void set(
        { in: p.path, entry: undefined, step: undefined, depth: undefined, disputed: undefined },
        Boolean(selected),
      ),
  });
  if (selected)
    return (
      <Panes
        title="Flows"
        side={side}
        inspector={
          <FlowSteps
            trace={trace}
            story={story}
            n={n}
            onScene={onScene}
            depth={depth}
            onDepth={(d) => void set({ depth: d === USUAL_DEPTH ? undefined : d })}
            onSure={given.disputed ? () => void set({ disputed: undefined }) : undefined}
          />
        }
      >
        <p>
          <button
            type="button"
            className="cx-link"
            onClick={() => {
              void set({ entry: undefined, step: undefined, depth: undefined, disputed: undefined }, true);
              document.getElementById("cx-main")?.focus(); // this button goes away
            }}
          >
            ← All entry points
          </button>
        </p>
        {trace.isError &&
          (trace.error instanceof ApiError && trace.error.problem.status === 404 ? (
            <p className="cx-empty">This entry point is no longer in the index.</p>
          ) : (
            <p className="cx-empty">Could not trace the flow. {trace.error.message}</p>
          ))}
        {trace.isLoading && <p className="cx-faint cx-wait">Following the calls.</p>}
        {trace.data && !flow && <p className="cx-empty">No flow starts at this entry point.</p>}
        {flow && story && (
          <FlowStory
            key={selected}
            ws={ws}
            flow={flow}
            story={story}
            n={n}
            onScene={onScene}
            picked={picked}
            disputed={given.disputed === true}
          />
        )}
      </Panes>
    );
  return (
    <Panes
      title="Flows"
      side={side}
      meta={entries.data ? `${plural(total, "entry point")}${kindWords(entries.data.pages[0]?.by_kind)}` : undefined}
    >
      <p className="cx-intro">
        Where the code starts running. Select an entry point to read what it does, a step at a time.
      </p>
      <div className="cx-note-filters">
        <Segmented<(typeof KINDS)[number][0]>
          label="Kind"
          value={kind}
          options={KINDS}
          onChange={(k) => void set({ kind: k || undefined })}
        />
        <FolderChip value={prefix} onClear={() => void set({ in: undefined })} />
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
              onClick={() => {
                picked.current = true;
                void set({ entry: e.id, step: undefined }, true);
              }}
            >
              <span className="cx-tag">{ENTRY_WORD[e.kind] ?? e.kind}</span> <span className="cx-mono">{e.name}</span>{" "}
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
          {`Show more (${num(items.length)} of ${num(total)})`}
        </Button>
      )}
    </Panes>
  );
}
