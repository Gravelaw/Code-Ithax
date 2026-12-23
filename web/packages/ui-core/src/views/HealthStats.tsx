import type { components } from "@codeithax/api-client";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { must, useApi } from "../api.tsx";
import { FolderRules } from "./FolderRules.tsx";
import { num, plural } from "./words.ts";

/** How many items of each list the block asks for; the counts are always whole. */
export const HEALTH_LIMIT = 20;

/** "and N more" under a list cut at the limit. */
function More({ shown, count }: { shown: number; count: number }) {
  return count > shown ? <p className="cx-faint">and {num(count - shown)} more</p> : null;
}

/** What is wrong with the files that have problems: "1 not read, 2 read with parse errors". */
function problemWords(failed: number, inPart: number): string {
  const parts = [failed > 0 && `${num(failed)} not read at all`, inPart > 0 && `${num(inPart)} read with parse errors`];
  return parts.filter(Boolean).join(", ");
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
 * (`GET /stats/health`); and the folder rules with what breaks them (STATS-10). */
export function HealthStats(props: { ws: string; prefix?: string }) {
  // Keyed on the workspace, so another workspace starts with none of the last one's lists.
  return <WorkspaceHealth key={props.ws} {...props} />;
}

function WorkspaceHealth({ ws, prefix = "" }: { ws: string; prefix?: string }) {
  const api = useApi();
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
      {health.isError && <p className="cx-empty">Could not load the health counts. {health.error.message}</p>}
      {h && (
        <>
          <div className="cx-kpis">
            <div className="cx-kpi">
              <span className="cx-kpi-label">Import cycles</span>
              <span className="cx-kpi-value">{num(h.cycles.count)}</span>
              <span className="cx-faint">
                {h.cycles.count === 0 ? `none ${where}` : `${plural(h.cycles.files, "file", "files")} ${where}`}
              </span>
            </div>
            <div className="cx-kpi">
              <span className="cx-kpi-label">Unused functions</span>
              <span className="cx-kpi-value">{num(h.unused.count)}</span>
              <span className="cx-faint">{where}; nothing calls or uses them</span>
              {(h.unused.disputed ?? 0) > 0 && (
                <span className="cx-faint">
                  {plural(h.unused.disputed, "more has", "more have")} only callers a closer check could not confirm
                </span>
              )}
            </div>
            <div className="cx-kpi">
              <span className="cx-kpi-label">Files with problems</span>
              <span className="cx-kpi-value">{num(h.unreadable.count)}</span>
              <span className="cx-faint">
                {h.unreadable.count === 0
                  ? `none ${where}`
                  : problemWords(h.unreadable.failed, h.unreadable.count - h.unreadable.failed)}
              </span>
            </div>
            <div className="cx-kpi">
              <span className="cx-kpi-label">Notes needing review</span>
              <span className="cx-kpi-value">{num(h.notes_needing_review)}</span>
              <span className="cx-faint">on symbols {where}</span>
            </div>
            {h.rules.items.length > 0 && (
              <div className="cx-kpi">
                <span className="cx-kpi-label">Broken folder rules</span>
                <span className="cx-kpi-value">{num(h.rules.items.filter((r) => r.count > 0).length)}</span>
                <span className="cx-faint">
                  of {plural(h.rules.items.length, "rule", "rules")}, {where}
                </span>
              </div>
            )}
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
                Files with problems
              </h3>
              <ul className="cx-rel-list" aria-labelledby="cx-unreadable-title">
                {h.unreadable.items.map((f) => (
                  <li key={f.path}>
                    <span className="cx-mono">{f.path}</span>{" "}
                    <span className="cx-faint">
                      {f.state === "failed"
                        ? "could not be read at all"
                        : `read with ${plural(f.parse_errors, "parse error", "parse errors")}`}
                    </span>
                  </li>
                ))}
              </ul>
              <More shown={h.unreadable.items.length} count={h.unreadable.count} />
            </section>
          )}
          <FolderRules ws={ws} rules={h.rules} where={where} />
        </>
      )}
    </section>
  );
}
