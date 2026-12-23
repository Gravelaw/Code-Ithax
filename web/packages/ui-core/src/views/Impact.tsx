import { ApiError, type components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useLiveJob } from "../live.ts";
import { useWorkspace } from "../workspace.ts";
import { JobRetry } from "./JobRetry.tsx";
import { useJobRun } from "./jobs.ts";
import "./notes/notes.css";
import { entryKey } from "./Flows.tsx";
import { useFilesSide, useFollow } from "./files/FilesPane.tsx";
import { symbolName } from "./notes/NoteParts.tsx";
import { Panes } from "./Panes.tsx";
import { MAX_IDS, testName } from "./Tests.tsx";
import { distanceText, noTestsText, useTestsFound } from "./testsFound.ts";
import "./explorer/explorer.css";
import "./overview/overview.css";
import "./impact.css";
import { useSetSearch } from "./address.ts";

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

/** The name after the last `:` or `::` of an id, for the symbol a row reaches through. */
const shortName = (id: string) => id.split(/::?/).at(-1) ?? id;

/** What a change affects (ADPT-03, UC-09; Screens.md "Impact"): a pasted diff, or the symbol in `?symbol=`, to
 * the symbols it changes, their callers a few calls up, the entry points among them and the tests to run. */
// Reads of these are not followed (services/impact.py), so "nothing reads it" would be a guess.
const NAMED_ONLY = new Set(["class", "struct", "interface", "module", "namespace", "type_alias"]);

const DEPTHS = [1, 2, 3, 4, 5];
const DEPTH = 3;

export function ImpactScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const navigate = useNavigate();
  const search = route.useSearch();
  const set = useSetSearch<typeof search>();
  const symbol = search.symbol ?? "";
  const [draft, setDraft] = useState("");
  const [diff, setDiff] = useState("");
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
  // A symbol in the address wins over a pasted diff, so a link always shows what it names.
  const asked = symbol ? { symbol_id: symbol } : diff ? { diff } : undefined;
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
              diff: symbol ? "" : diff,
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
  const open = (id: string) => navigate({ to: "/explorer", search: { symbol: id } });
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
            {`${d} ${d === 1 ? "call" : "calls"}`}
          </option>
        ))}
      </select>
    </label>
  );
  // Files opens to the symbol weighed while Sync is on; a symbol picked there is weighed here.
  useFollow(ws, symbol ? { symbol } : undefined);
  const side = useFilesSide(ws, {
    selected: symbol || undefined,
    onSymbol: (id) => set({ symbol: id }, true),
  });
  return (
    <Panes
      title="Impact"
      side={side}
      meta={r ? `${r.changed.length} changed · ${r.tests.length} tests to run` : undefined}
    >
      <p className="cx-intro">
        What a change reaches: the tests to run first, the symbols it changes, their callers and the entry points among
        them.
      </p>
      {/* One row of controls under the diff: how far up the callers go, then Show impact. */}
      {symbol ? (
        <div className="cx-note-filters">
          <p className="cx-impact-of">
            Impact of{" "}
            <span className="cx-mono" title={symbol}>
              {symbolName(symbol)}
            </span>{" "}
            <span className="cx-faint">{symbol.split(":")[1]}</span>
          </p>
          {depthField}
          <Button className="cx-button" onPress={() => set({ symbol: undefined }, true)}>
            Paste a diff instead
          </Button>
        </div>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setDiff(draft.trim() ? `${draft.trimEnd()}\n` : "");
          }}
        >
          <label className="cx-field-label cx-impact-diff">
            Diff
            <textarea
              className="cx-input cx-mono"
              rows={8}
              value={draft}
              placeholder="Paste the output of git diff --relative, or choose Impact on a symbol in Explorer"
              onChange={(e) => setDraft(e.target.value)}
            />
          </label>
          <div className="cx-note-filters">
            {depthField}
            <Button type="submit" className="cx-button cx-primary">
              Show impact
            </Button>
          </div>
        </form>
      )}
      {impact.isError &&
        (impact.error instanceof ApiError && impact.error.problem.status === 404 ? (
          <p className="cx-empty">This symbol is no longer in the index.</p>
        ) : (
          <p className="cx-empty">Could not work out the impact. {impact.error.message}</p>
        ))}
      {r && (
        <>
          {r.changed.length === 0 && r.removed.length === 0 && (
            <p className="cx-empty">The change touches no indexed symbol.</p>
          )}
          {r.unindexed.length > 0 && (
            <p className="cx-faint">{`Not in the index, so not followed: ${r.unindexed.join(", ")}.`}</p>
          )}
          {r.unread.length > 0 && (
            <p className="cx-faint">{`Merge diffs not read, so not followed: ${r.unread.join(", ")}.`}</p>
          )}
          {r.truncated && (
            <p className="cx-faint">Not everything is shown: a limit cut the changed symbols, callers or tests.</p>
          )}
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
                  {r.tests.length > MAX_IDS ? `Run the first ${MAX_IDS}` : `Run these ${r.tests.length}`}
                </Button>
                {run.error && <p className="cx-empty">{run.error}</p>}
                <JobRetry run={run} />
                <ul className="cx-rel-list">
                  {r.tests.map((t: TestToRun) => (
                    <li key={t.id}>
                      <button
                        type="button"
                        className="cx-edge-row"
                        title={t.id}
                        onClick={() => navigate({ to: "/tests", search: { test: t.id } })}
                      >
                        <span className="cx-mono">{testName(t).name}</span>{" "}
                        <span className="cx-faint">{testName(t).file}</span>{" "}
                        <span className="cx-faint">
                          {REASON[t.reason] ?? t.reason}
                          {t.via && t.reason !== "changed" ? ` · ${shortName(t.via)}` : ""}
                        </span>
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
                  <button type="button" className="cx-edge-row" title={c.id} onClick={() => open(c.id)}>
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
                      ? "No caller found. Code that only names a changed class or module is not listed."
                      : "Nothing calls or reads the changed code."}
              </p>
            )}
            {hidden > 0 && (
              <p className="cx-warn-note">
                {hidden === 1 ? "1 possible caller is" : `${hidden.toLocaleString("en")} possible callers are`} left
                out, because the index is not sure of {hidden === 1 ? "it" : "them"}. Entry points and tests may be
                missing too.{" "}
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
                {r.unfollowed === 1 ? "1 call" : `${r.unfollowed.toLocaleString("en")} calls`} named like the changed
                code or its callers could not be followed, so callers, entry points and tests may be missing.
              </p>
            )}
            <ul className="cx-rel-list">
              {r.affected.map((a) => (
                <li key={a.id}>
                  <button type="button" className="cx-edge-row" title={a.id} onClick={() => open(a.id)}>
                    <span className="cx-kind-tag">{a.kind}</span> <span className="cx-mono">{a.name}</span>{" "}
                    <span className="cx-faint">{`${a.path} · ${distanceText(a.depth, shortName(a.via))}`}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
          <section aria-label="Entry points">
            <h3>Entry points</h3>
            {r.flows.length === 0 && (
              <p className="cx-empty">
                {hidden > 0
                  ? "No confirmed path from an entry point reaches the changed code."
                  : "No entry point reaches the changed code."}
              </p>
            )}
            <ul className="cx-rel-list">
              {r.flows.map((f) => (
                <li key={entryKey(f.entry)}>
                  <button
                    type="button"
                    className="cx-edge-row"
                    onClick={() => navigate({ to: "/flows", search: { entry: f.entry.id } })}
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
    </Panes>
  );
}
