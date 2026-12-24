import { ApiError, type components } from "@codeithax/api-client";
import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useLiveJob } from "../live.ts";
import { useWorkspace } from "../workspace.ts";
import { useAddress } from "./address.ts";
import { ChangeParts } from "./ChangeParts.tsx";
import { entryKey } from "./entry.ts";
import { Beside } from "./explorer/Beside.tsx";
import { SymbolSearch } from "./explorer/SymbolSearch.tsx";
import { useFilesSide, useFollow } from "./files/FilesPane.tsx";
import { JobRetry } from "./JobRetry.tsx";
import { useJobRun } from "./jobs.ts";
import { symbolName } from "./notes/NoteParts.tsx";
import { Panes } from "./Panes.tsx";
import { MAX_IDS, testName } from "./testRow.tsx";
import { distanceText, noTestsText, useTestsFound } from "./testsFound.ts";
import { num, plural } from "./words.ts";

export type ImpactResult = components["schemas"]["ImpactOut"];
type TestToRun = components["schemas"]["ImpactTestOut"];

const route = getRouteApi("/impact");

/** Why a test is to be run (ADR-51 addendum), in the order the server ranks them. */
const REASON: Record<string, string> = {
  changed: "Changed itself",
  coverage: "Ran the changed code",
  static: "Linked to the changed code",
  naming: "Named after the changed code",
  reachable: "Tests a caller",
};

/** Why to run a test, and through which symbol: none when that is the test itself, which reaches the change. */
function reasonText(t: TestToRun): string {
  const itself = t.via === t.symbol_id;
  if (t.reason === "reachable" && itself) return "Reaches the changed code";
  return `${REASON[t.reason] ?? t.reason}${t.via && !itself && t.reason !== "changed" ? ` · ${shortName(t.via)}` : ""}`;
}

/** The diff pasted last in this tab, so that Back from a result it led to shows it again. By query client: one
 * for each page (and each test). */
const pasted = new WeakMap<QueryClient, { ws: string; draft: string; diff: string }>();

/** The name after the last `:` or `::` of an id, for the symbol a row reaches through. */
const shortName = (id: string) => id.split(/::?/).at(-1) ?? id;

/** What a change affects (ADPT-03, UC-09; Screens.md "Impact"): the uncommitted changes, the symbol in
 * `?symbol=` or a pasted diff (`?paste=`), to the symbols it changes, their callers a few calls up, the entry points among them and the tests to run. */
// Reads of these are not followed (services/impact.py), so "nothing reads it" would be a guess.
const NAMED_ONLY = new Set(["class", "struct", "interface", "module", "namespace", "type_alias"]);

const DEPTHS = [1, 2, 3, 4, 5];
const DEPTH = 3;

export function ImpactScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const navigate = useNavigate();
  const [search, set] = useAddress(route.useSearch(), ws, ["at", "test"]);
  const symbol = search.symbol ?? "";
  const pasting = !symbol && Boolean(search.paste);
  const changes = !symbol && !pasting;
  const [choosing, setChoosing] = useState(false);
  const client = useQueryClient();
  const kept = pasted.get(client)?.ws === ws ? pasted.get(client) : undefined;
  const [draft, setDraft] = useState(kept?.draft ?? "");
  const [diff, setDiff] = useState(kept?.diff ?? "");
  // Low-confidence and disputed callers are left out, and counted, until the person asks for them.
  const unsure = search.unsure ?? false;
  const depth = DEPTHS.find((d) => d === search.depth) ?? DEPTH;
  // A diff belongs to the workspace it was pasted in.
  const [diffOf, setDiffOf] = useState(ws);
  if (diffOf !== ws) {
    setDiffOf(ws);
    setDraft("");
    setDiff("");
  }
  useEffect(() => {
    if (ws && diffOf === ws) pasted.set(client, { ws, draft, diff });
  }, [client, ws, diffOf, draft, diff]);
  // What the address names wins over a pasted diff, so a link always shows it.
  const asked = symbol ? { symbol_id: symbol } : changes ? { uncommitted: true } : diff ? { diff } : undefined;
  const impact = useQuery({
    queryKey: ["impact", ws, asked, depth, unsure],
    enabled: Boolean(ws && asked),
    queryFn: async () =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/impact", {
            params: { path: { ws } },
            body: {
              symbol_id: symbol,
              diff: symbol || changes ? "" : diff,
              // Only when asked for: an older server refuses a field it does not know.
              ...(changes ? { uncommitted: true } : ({} as { uncommitted: boolean })),
              depth,
              limit: 500,
              min_confidence: unsure ? "low" : "medium",
              include_disputed: unsure,
            },
          })
        ).data,
      ),
  });
  const r = impact.data;
  const hidden = (r?.hidden?.disputed ?? 0) + (r?.hidden?.low_confidence ?? 0); // an older server counts none
  const found = useTestsFound(ws || undefined);
  const tests = (r?.tests ?? []).slice(0, MAX_IDS);
  const run = useJobRun(
    ws,
    async () =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/tests/run", {
            params: { path: { ws } },
            body: { test_ids: tests.map((t) => t.id) },
          })
        ).data,
      ),
    "test run",
    ["tests", "test-gaps", "tests-flaky", "test-history", "impact"],
  );
  const busy = Boolean(useLiveJob(ws, "tests.run")) || run.running;
  // A row shows its code beside the list, whatever kind it is; where else it opens stands under the code.
  const at = asked ? search.at : undefined;
  const open = (id?: string, test?: string) => void set({ at: id, test }, true);
  // Every case of a parametrized test has the one symbol, so the row picked says which it is.
  const isAt = (t: TestToRun) => at !== undefined && t.symbol_id === at && (search.test ?? t.id) === t.id;
  const test = r?.tests.find(isAt);
  const entry = r?.flows.find((f) => f.entry.id === at)?.entry;
  // Without git there is no telling what changed: not a failure, the screen says what it needs.
  const noGit = impact.error instanceof ApiError && impact.error.problem.code === "not_git";
  // With nothing changed there is nothing to weigh, so the way to a function is open.
  const unchanged = Boolean(changes && r && r.changed.length === 0 && r.removed.length === 0);
  const finding = choosing || unchanged || noGit;
  const weigh = (what: { symbol?: string; paste?: true }) => {
    setChoosing(false);
    void set({ symbol: undefined, paste: undefined, at: undefined, test: undefined, ...what }, true);
  };
  const depthField = (
    <label className="cx-field-label">
      Callers up to
      <select
        className="cx-input"
        value={depth}
        onChange={(e) => {
          const to = Number(e.target.value);
          void set({ depth: to === DEPTH ? undefined : to });
        }}
      >
        {DEPTHS.map((d) => (
          <option key={d} value={d}>
            {`${plural(d, "call")}`}
          </option>
        ))}
      </select>
    </label>
  );
  // Files opens to the symbol weighed, or shown beside the list, while Sync is on.
  const target = at ?? symbol;
  useFollow(ws, target ? { symbol: target } : undefined);
  const side = useFilesSide(ws, {
    selected: target || undefined,
  });
  return (
    <Panes
      title="Impact"
      side={side}
      meta={r ? `${num(r.changed.length)} changed · ${plural(r.tests.length, "test")} to run` : undefined}
      picked={at}
      inspectorFor={at}
      inspector={
        ws && at ? (
          <Beside
            ws={ws}
            at={at}
            onAt={(id) => open(id)}
            links={
              <>
                {test && (
                  <Button className="cx-button" onPress={() => navigate({ to: "/tests", search: { test: test.id } })}>
                    Open in Tests
                  </Button>
                )}
                {entry && (
                  <Button className="cx-button" onPress={() => navigate({ to: "/flows", search: { entry: entry.id } })}>
                    Open in Flows
                  </Button>
                )}
              </>
            }
          />
        ) : undefined
      }
    >
      <ChangeParts at="impact" />
      <p className="cx-intro">
        What a change reaches: the tests to run first, the code it changes, what calls that code, and the places where
        the program starts among them.
      </p>
      <div className="cx-note-filters">
        <p className="cx-impact-of">
          {symbol ? (
            <>
              Impact of{" "}
              <span className="cx-mono" title={symbol}>
                {symbolName(symbol)}
              </span>{" "}
              <span className="cx-faint">{symbol.split(":")[1]}</span>
            </>
          ) : changes ? (
            "Impact of your uncommitted changes"
          ) : (
            "Impact of a pasted diff"
          )}
        </p>
        {depthField}
      </div>
      {/* The usual question is answered at once; the others are one press away. */}
      <p className="cx-impact-ways">
        See instead:{" "}
        {!changes && (
          <button type="button" className="cx-link" onClick={() => weigh({})}>
            my uncommitted changes
          </button>
        )}
        {!unchanged && !noGit && (
          <button type="button" className="cx-link" aria-expanded={choosing} onClick={() => setChoosing(!choosing)}>
            {symbol ? "another function" : "a function"}
          </button>
        )}
        {!pasting && (
          <button type="button" className="cx-link" onClick={() => weigh({ paste: true })}>
            a pasted diff
          </button>
        )}
      </p>
      {finding && ws && (
        <SymbolSearch
          ws={ws}
          langs={[]}
          hint="Type the name of a function or class to see what changing it would reach."
          onSelect={(id) => weigh({ symbol: id })}
        />
      )}
      {pasting && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void set({ at: undefined, test: undefined }); // of the change before
            setDiff(draft.trim() ? `${draft.trimEnd()}\n` : "");
          }}
        >
          <label className="cx-field-label cx-impact-diff">
            Diff
            <textarea
              className="cx-input cx-mono"
              rows={8}
              value={draft}
              placeholder="Paste the output of git diff --relative"
              onChange={(e) => setDraft(e.target.value)}
            />
          </label>
          <Button type="submit" className="cx-button cx-primary" isDisabled={!draft.trim() && !diff}>
            Show impact
          </Button>
        </form>
      )}
      {impact.isError &&
        (impact.error instanceof ApiError && impact.error.problem.status === 404 ? (
          <p className="cx-empty">This function or class is no longer in the project.</p>
        ) : noGit ? (
          <p className="cx-empty">
            This folder is not in a git repository, so your changes are not known. Choose a function above to see what
            changing it would reach.
          </p>
        ) : (
          <p className="cx-empty">Could not work out the impact. {impact.error.message}</p>
        ))}
      {r && (
        <>
          {r.changed.length === 0 && r.removed.length === 0 && (
            <p className="cx-empty">
              {changes
                ? "You have no uncommitted changes to a function, class or other code. Choose one above to see what changing it would reach."
                : "The change touches no function, class or other code."}
            </p>
          )}
          {r.unindexed.length > 0 && (
            <p className="cx-faint">{`Not read as code, so not followed: ${r.unindexed.join(", ")}.`}</p>
          )}
          {r.unread.length > 0 && (
            <p className="cx-faint">
              {`${changes ? "Changed but could not be read" : "Merge diffs not read"}, so not followed: ${r.unread.join(", ")}.`}
            </p>
          )}
          {r.truncated && (
            <p className="cx-faint">Not everything is shown: a limit cut the changed code, callers or tests.</p>
          )}
          {!unchanged && (
            <>
              <section aria-label="Tests to run">
                <h3>Tests to run</h3>
                {r.tests.length === 0 ? (
                  <p className="cx-empty">
                    {noTestsText(
                      false,
                      found,
                      `No test is linked to this change or its ${hidden > 0 ? "confirmed callers" : "callers"}.`,
                    )}
                  </p>
                ) : (
                  <>
                    <Button className="cx-button" isDisabled={busy} onPress={run.run}>
                      {r.tests.length > MAX_IDS ? `Run the first ${num(MAX_IDS)}` : `Run these ${num(r.tests.length)}`}
                    </Button>
                    {run.error && (
                      <p className="cx-empty" role="alert">
                        {run.error}
                      </p>
                    )}
                    <JobRetry run={run} />
                    <ul className="cx-rel-list">
                      {r.tests.map((t: TestToRun) => (
                        <li key={t.id}>
                          <button
                            type="button"
                            className="cx-edge-row"
                            title={t.id}
                            aria-current={isAt(t) ? "true" : undefined}
                            onClick={() =>
                              t.symbol_id ? open(t.symbol_id, t.id) : navigate({ to: "/tests", search: { test: t.id } })
                            }
                          >
                            <span className="cx-mono">{testName(t).name}</span>{" "}
                            <span className="cx-faint">{testName(t).file}</span>{" "}
                            <span className="cx-faint">{reasonText(t)}</span>
                            {t.stale && <span className="cx-tag">coverage out of date</span>}
                          </button>
                        </li>
                      ))}
                    </ul>
                  </>
                )}
              </section>
              <section aria-label="Changed">
                <h3>Changed</h3>
                <ul className="cx-rel-list">
                  {r.changed.map((c) => (
                    <li key={c.id}>
                      <button
                        type="button"
                        className="cx-edge-row"
                        title={c.id}
                        aria-current={c.id === at ? "true" : undefined}
                        onClick={() => open(c.id)}
                      >
                        <span className="cx-kind-tag">{c.kind}</span> <span className="cx-mono">{c.name}</span>{" "}
                        <span className="cx-faint">
                          {c.path}
                          {c.lines.length > 0 ? `:${c.lines.join(", ")}` : ""}
                        </span>
                      </button>
                    </li>
                  ))}
                  {r.removed.map((id) => (
                    <li key={id}>
                      <span className="cx-edge-row" title={id}>
                        <span className="cx-mono">{shortName(id)}</span> <span className="cx-faint">{id}</span>{" "}
                        <span className="cx-tag">removed</span>
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
              <section aria-label="Callers">
                <h3>Callers</h3>
                {r.affected.length === 0 && (
                  <p className="cx-empty">
                    {hidden > 0
                      ? "No confirmed caller."
                      : (r.unfollowed ?? 0) > 0
                        ? "No caller found."
                        : r.changed.some((c) => NAMED_ONLY.has(c.kind))
                          ? "No caller found. Code that only names a changed class or file is not listed."
                          : "Nothing calls or reads the changed code."}
                  </p>
                )}
                {hidden > 0 && (
                  <p className="cx-warn-note">
                    {hidden === 1 ? "1 possible caller is" : `${num(hidden)} possible callers are`} left out, because
                    the index is not sure of {hidden === 1 ? "it" : "them"}. Starting points and tests may be missing
                    too.{" "}
                    <button type="button" className="cx-link" onClick={() => void set({ unsure: true })}>
                      Include {hidden === 1 ? "it" : "them"}
                    </button>
                  </p>
                )}
                {unsure && (
                  <p className="cx-faint">
                    Callers the index is not sure of are included.{" "}
                    <button type="button" className="cx-link" onClick={() => void set({ unsure: undefined })}>
                      Leave them out
                    </button>
                  </p>
                )}
                {(r.unfollowed ?? 0) > 0 && (
                  <p className="cx-warn-note">
                    {r.unfollowed === 1 ? "1 call" : `${num(r.unfollowed)} calls`} named like the changed code or its
                    callers could not be followed, so callers, starting points and tests may be missing.
                  </p>
                )}
                <ul className="cx-rel-list">
                  {r.affected.map((a) => (
                    <li key={a.id}>
                      <button
                        type="button"
                        className="cx-edge-row"
                        title={a.id}
                        aria-current={a.id === at ? "true" : undefined}
                        onClick={() => open(a.id)}
                      >
                        <span className="cx-kind-tag">{a.kind}</span> <span className="cx-mono">{a.name}</span>{" "}
                        <span className="cx-faint">{`${a.path} · ${distanceText(a.depth, shortName(a.via))}`}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
              <section aria-label="Where it starts">
                <h3>Where it starts</h3>
                {r.flows.length === 0 && (
                  <p className="cx-empty">
                    {hidden > 0
                      ? "No confirmed path from where the program starts reaches the changed code."
                      : "Nothing the program starts with reaches the changed code."}
                  </p>
                )}
                <ul className="cx-rel-list">
                  {r.flows.map((f) => (
                    <li key={entryKey(f.entry)}>
                      <button
                        type="button"
                        className="cx-edge-row"
                        aria-current={f.entry.id === at ? "true" : undefined}
                        onClick={() => open(f.entry.id)}
                      >
                        <span className="cx-mono">{f.entry.name}</span>{" "}
                        <span className="cx-faint">
                          {f.entry.detail ? `${f.entry.detail} · ` : ""}
                          {f.depth === 0 ? "is changed itself" : distanceText(f.depth, shortName(f.via))}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            </>
          )}
        </>
      )}
    </Panes>
  );
}
