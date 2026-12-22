import type { components } from "@codeithax/api-client";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Input, Label, SearchField } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useFolderHint } from "./folderHint.ts";

/** How many items of each list the block asks for; the counts are always whole. */
export const HEALTH_LIMIT = 20;

const fmt = new Intl.NumberFormat("en");
const plural = (n: number, one: string, many: string) => `${fmt.format(n)} ${n === 1 ? one : many}`;

/** "and N more" under a list cut at the limit. */
function More({ shown, count }: { shown: number; count: number }) {
  return count > shown ? <p className="cx-faint">and {fmt.format(count - shown)} more</p> : null;
}

/** A list of functions, each opening in the Explorer; nothing when it is empty. */
function SymbolLinks(props: { id: string; title: string; items: components["schemas"]["SymbolOut"][]; count: number }) {
  const { id, title, items, count } = props;
  const navigate = useNavigate();
  if (items.length === 0) return null;
  return (
    <section aria-labelledby={id}>
      <h3 id={id} className="cx-rel-head">
        {title}
      </h3>
      <ul className="cx-rel-list" aria-labelledby={id}>
        {items.map((s) => (
          <li key={s.id}>
            <button
              type="button"
              className="cx-edge-row"
              onClick={() => navigate({ to: "/explorer", search: { symbol: s.id } })}
            >
              <span className="cx-mono">{s.qualname}</span>
              <span className="cx-faint">
                {s.path}:{s.start_line}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <More shown={items.length} count={count} />
    </section>
  );
}

/** Health counts under a folder or file (STATS-07; Screens.md "Project stats"): import cycles between
 * files, functions nothing in the project uses, files that could not be read, and notes waiting for review
 * (`GET /stats/health`). */
export function HealthStats({ ws }: { ws: string }) {
  // Keyed on the workspace, so another workspace starts with no folder and none of the last one's lists.
  return <WorkspaceHealth key={ws} ws={ws} />;
}

function WorkspaceHealth({ ws }: { ws: string }) {
  const hint = useFolderHint(ws, " (Enter to apply)");
  const api = useApi();
  const [draft, setDraft] = useState("");
  const [prefix, setPrefix] = useState("");
  const health = useQuery({
    queryKey: ["stats-health", ws, prefix],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/stats/health", {
            params: { path: { ws }, query: { prefix, limit: HEALTH_LIMIT } },
          })
        ).data,
      ),
  });
  const h = health.data;
  // Worded from the folder the numbers are for, not the one being loaded.
  const shown = h?.path_prefix ?? prefix;
  const where = shown ? `under ${shown}` : "in the project";
  return (
    <section className="cx-stats-block" aria-labelledby="cx-health-title">
      <h2 id="cx-health-title" className="cx-block-title">
        Health
      </h2>
      <SearchField
        className="cx-field"
        value={draft}
        onChange={setDraft}
        onSubmit={() => setPrefix(draft.trim())}
        onClear={() => setPrefix("")}
      >
        <Label className="cx-field-label">Folder or file</Label>
        <Input className="cx-input" placeholder={hint} />
      </SearchField>
      {health.isError && <p className="cx-empty">Could not load the health counts. {health.error.message}</p>}
      {h && (
        <>
          <div className="cx-kpis">
            <div className="cx-kpi">
              <span className="cx-kpi-label">Import cycles</span>
              <span className="cx-kpi-value">{fmt.format(h.cycles.count)}</span>
              <span className="cx-faint">
                {h.cycles.count === 0 ? `none ${where}` : `${plural(h.cycles.files, "file", "files")} ${where}`}
              </span>
            </div>
            <div className="cx-kpi">
              <span className="cx-kpi-label">Unused functions</span>
              <span className="cx-kpi-value">{fmt.format(h.unused.count)}</span>
              <span className="cx-faint">{where}; nothing calls or uses them</span>
              {(h.unused.disputed ?? 0) > 0 && (
                <span className="cx-faint">
                  {plural(h.unused.disputed, "more has", "more have")} only callers a closer check could not confirm
                </span>
              )}
            </div>
            <div className="cx-kpi">
              <span className="cx-kpi-label">Unreadable files</span>
              <span className="cx-kpi-value">{fmt.format(h.unreadable.count)}</span>
              <span className="cx-faint">
                {h.unreadable.count === 0 ? `none ${where}` : `${fmt.format(h.unreadable.failed)} could not be indexed`}
              </span>
            </div>
            <div className="cx-kpi">
              <span className="cx-kpi-label">Notes needing review</span>
              <span className="cx-kpi-value">{fmt.format(h.notes_needing_review)}</span>
              <span className="cx-faint">on symbols {where}</span>
            </div>
          </div>
          {h.cycles.items.length > 0 && (
            <section aria-labelledby="cx-cycles-title">
              <h3 id="cx-cycles-title" className="cx-rel-head">
                Import cycles, largest first
              </h3>
              <ol className="cx-rel-list" aria-labelledby="cx-cycles-title">
                {h.cycles.items.map((c) => (
                  <li key={c.files.join("\n")} className="cx-mono">
                    {c.files.join(", ")}
                  </li>
                ))}
              </ol>
              <More shown={h.cycles.items.length} count={h.cycles.count} />
            </section>
          )}
          <SymbolLinks id="cx-unused-title" title="Unused functions" items={h.unused.items} count={h.unused.count} />
          <SymbolLinks
            id="cx-doubted-title"
            title="Functions with only callers a closer check could not confirm"
            items={h.unused.disputed_items ?? []}
            count={h.unused.disputed ?? 0}
          />
          {h.unreadable.items.length > 0 && (
            <section aria-labelledby="cx-unreadable-title">
              <h3 id="cx-unreadable-title" className="cx-rel-head">
                Unreadable files
              </h3>
              <ul className="cx-rel-list" aria-labelledby="cx-unreadable-title">
                {h.unreadable.items.map((f) => (
                  <li key={f.path}>
                    <span className="cx-mono">{f.path}</span>{" "}
                    <span className="cx-faint">
                      {f.state === "failed"
                        ? "could not be indexed"
                        : `read with ${plural(f.parse_errors, "parse error", "parse errors")}`}
                    </span>
                  </li>
                ))}
              </ul>
              <More shown={h.unreadable.items.length} count={h.unreadable.count} />
            </section>
          )}
        </>
      )}
    </section>
  );
}
