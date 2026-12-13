import type { components } from "@codeithax/api-client";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import { HealthStats } from "./HealthStats.tsx";
import { HotspotStats } from "./HotspotStats.tsx";
import { Panes } from "./Panes.tsx";
import { StatsTrend } from "./StatsTrend.tsx";
import { TestStats } from "./TestStats.tsx";
import { langName } from "./Workspaces.tsx";
import "./stats.css";

type Stats = components["schemas"]["ProjectStatsOut"];
type Language = components["schemas"]["LanguageShareOut"];
type GroupBy = Stats["group_by"];

const fmt = new Intl.NumberFormat("en");
const pct = (share: number) => `${Math.round(share * 100)}%`;

/** Up to four languages in the fixed chart colours; the rest fold into Other (design system: Charts). */
export function shareSeries(langs: Language[], by: "code" | "files") {
  const key = by === "code" ? "code_share" : "file_share";
  const sorted = [...langs].sort((a, b) => b[key] - a[key]);
  const top = sorted
    .slice(0, 4)
    .map((l, i) => ({ label: langName(l.lang), share: l[key], color: `var(--chart-${i + 1})` }));
  const rest = sorted.slice(4).reduce((s, l) => s + l[key], 0);
  return rest > 0 ? [...top, { label: "Other", share: rest, color: "var(--text-faint)" }] : top;
}

function Tile({ label, value, sub }: { label: string; value: number; sub?: string }) {
  return (
    <div className="cx-kpi">
      <span className="cx-kpi-label">{label}</span>
      <span className="cx-kpi-value">{fmt.format(value)}</span>
      {sub && <span className="cx-faint">{sub}</span>}
    </div>
  );
}

function LanguageShare({ langs }: { langs: Language[] }) {
  const [by, setBy] = useState<"code" | "files">("code");
  const series = shareSeries(langs, by);
  return (
    <section className="cx-stats-block" aria-labelledby="cx-lang-title">
      <h2 id="cx-lang-title" className="cx-block-title">
        Languages
      </h2>
      <ToggleButtonGroup
        aria-label="Share of"
        className="cx-segmented"
        selectionMode="single"
        disallowEmptySelection
        selectedKeys={[by]}
        onSelectionChange={(k) => setBy([...k][0] as "code" | "files")}
      >
        <ToggleButton id="code" className="cx-seg-item">
          Code lines
        </ToggleButton>
        <ToggleButton id="files" className="cx-seg-item">
          Files
        </ToggleButton>
      </ToggleButtonGroup>
      <div className="cx-share-bar" aria-hidden="true">
        {series.map((s) => (
          <span key={s.label} style={{ width: `${s.share * 100}%`, background: s.color }} />
        ))}
      </div>
      <ul className="cx-share-legend">
        {series.map((s) => (
          <li key={s.label}>
            <span className="cx-swatch" style={{ background: s.color }} aria-hidden="true" />
            {s.label} <span className="cx-faint">{pct(s.share)}</span>
          </li>
        ))}
      </ul>
      <table className="cx-table">
        <caption className="cx-faint">Languages as a table</caption>
        <thead>
          <tr>
            <th>Language</th>
            <th className="cx-num">Files</th>
            <th className="cx-num">Code lines</th>
            <th className="cx-num">Share of code</th>
          </tr>
        </thead>
        <tbody>
          {langs.map((l) => (
            <tr key={l.lang}>
              <td>{langName(l.lang)}</td>
              <td className="cx-num">{fmt.format(l.files)}</td>
              <td className="cx-num">{fmt.format(l.code)}</td>
              <td className="cx-num">{pct(l.code_share)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/** The server's group key is empty for files outside any sub-project or folder. */
export function blankKey(groupBy: GroupBy) {
  return groupBy === "subproject" ? "(no sub-project)" : groupBy === "folder" ? "(project root)" : "(none)";
}

/** Project stats: lines, languages, symbols, tests and the largest files and functions (STATS-01, 02, 03,
 * 05, 06). */
export function StatsScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const [groupBy, setGroupBy] = useState<GroupBy>("folder");
  const [includeTests, setIncludeTests] = useState(true);
  const [includeGenerated, setIncludeGenerated] = useState(false);
  const stats = useQuery({
    queryKey: ["stats", ws, groupBy, includeTests, includeGenerated],
    enabled: Boolean(ws),
    placeholderData: keepPreviousData,
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/stats", {
            params: {
              path: { ws },
              query: { group_by: groupBy, include_tests: includeTests, include_generated: includeGenerated },
            },
          })
        ).data,
      ),
  });
  const s = stats.data;
  const symbols = s ? Object.values(s.symbol_kinds).reduce((a, b) => a + b, 0) : 0;
  return (
    <Panes title="Project stats" meta={s ? `${fmt.format(s.app.files + s.tests.files)} files counted` : undefined}>
      <div className="cx-stats-options">
        <label className="cx-check">
          <input type="checkbox" checked={includeTests} onChange={(e) => setIncludeTests(e.target.checked)} />
          Include tests
        </label>
        <label className="cx-check">
          <input type="checkbox" checked={includeGenerated} onChange={(e) => setIncludeGenerated(e.target.checked)} />
          Include generated code
        </label>
        <span className="cx-faint">Lines are counted from the parse tree.</span>
      </div>
      {stats.isError && <p className="cx-empty">Could not load the stats. {stats.error.message}</p>}
      {s && (
        <>
          <div className="cx-kpis">
            <Tile label="App code lines" value={s.app.code} sub={`${fmt.format(s.app.files)} files`} />
            <Tile label="Comment lines" value={s.app.comment} />
            <Tile label="Test code lines" value={s.tests.code} sub={`${fmt.format(s.tests.files)} files`} />
            <Tile label="Symbols" value={symbols} sub={s.include_tests ? "in app and tests" : "in app code"} />
            {s.generated_files > 0 && (
              <Tile
                label="Generated files"
                value={s.generated_files}
                sub={s.include_generated ? "included" : "left out"}
              />
            )}
          </div>
          {/* Two columns on a wide window (the mockup's dashboard): code and tests on the left, health and
              change on the right; one column when narrow. */}
          <div className="cx-stats-dash">
            <div className="cx-stats-col">
              {s.languages.length > 0 && <LanguageShare langs={s.languages} />}
              <TestStats ws={ws} />
              <StatsTrend ws={ws} />
            </div>
            <div className="cx-stats-col">
              <HealthStats ws={ws} />
              <HotspotStats ws={ws} />
            </div>
          </div>
          <section className="cx-stats-block" aria-labelledby="cx-groups-title">
            <h2 id="cx-groups-title" className="cx-block-title">
              Breakdown
            </h2>
            <label className="cx-field-label">
              Group by{" "}
              <select className="cx-input" value={groupBy} onChange={(e) => setGroupBy(e.target.value as GroupBy)}>
                <option value="language">Language</option>
                <option value="subproject">Sub-project</option>
                <option value="folder">Folder</option>
                <option value="file">File</option>
              </select>
            </label>
            <table className="cx-table">
              <thead>
                <tr>
                  <th>{groupBy === "subproject" ? "Sub-project" : groupBy[0]?.toUpperCase() + groupBy.slice(1)}</th>
                  <th className="cx-num">Files</th>
                  <th className="cx-num">Code</th>
                  <th className="cx-num">Comment</th>
                  <th className="cx-num">Blank</th>
                  <th className="cx-num">Symbols</th>
                </tr>
              </thead>
              <tbody>
                {s.groups.map((g) => (
                  <tr key={g.key}>
                    <td className={groupBy === "language" ? undefined : "cx-mono"}>
                      {!g.key ? blankKey(groupBy) : groupBy === "language" ? langName(g.key) : g.key}
                    </td>
                    <td className="cx-num">{fmt.format(g.files)}</td>
                    <td className="cx-num">{fmt.format(g.code)}</td>
                    <td className="cx-num">{fmt.format(g.comment)}</td>
                    <td className="cx-num">{fmt.format(g.blank)}</td>
                    <td className="cx-num">{fmt.format(g.symbols)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {s.truncated && <p className="cx-empty">Only the largest groups are listed.</p>}
          </section>
          <div className="cx-stats-columns">
            <section className="cx-stats-block" aria-labelledby="cx-kinds-title">
              <h2 id="cx-kinds-title" className="cx-block-title">
                Symbols by kind
              </h2>
              <dl className="cx-kinds">
                {Object.entries(s.symbol_kinds)
                  .sort((a, b) => b[1] - a[1])
                  .map(([kind, n]) => (
                    <div key={kind}>
                      <dt>{kind}</dt>
                      <dd className="cx-num">{fmt.format(n)}</dd>
                    </div>
                  ))}
              </dl>
            </section>
            <section className="cx-stats-block" aria-labelledby="cx-largest-title">
              <h2 id="cx-largest-title" className="cx-block-title">
                Largest functions
              </h2>
              <ul className="cx-rel-list">
                {s.largest_functions.map((f) => (
                  <li key={f.id} className="cx-largest">
                    <Link to="/explorer" search={{ symbol: f.id }} className="cx-mono">
                      {f.qualname}
                    </Link>
                    <span className="cx-faint">
                      {f.path}:{f.start_line} · {fmt.format(f.lines)} lines
                    </span>
                  </li>
                ))}
              </ul>
              <h2 className="cx-block-title">Largest files</h2>
              <ul className="cx-rel-list">
                {s.largest_files.map((f) => (
                  <li key={f.path} className="cx-largest">
                    <span className="cx-mono">{f.path}</span>
                    <span className="cx-faint">
                      {langName(f.lang)} · {fmt.format(f.code)} code lines
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          </div>
        </>
      )}
    </Panes>
  );
}
