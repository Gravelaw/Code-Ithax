import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { must, useApi } from "../../api.tsx";
import { useTestsFound } from "../testsFound.ts";
import { num, plural } from "../words.ts";

export type OverlayKind = "none" | "cycles" | "unused" | "untested";
export type OverlayData = components["schemas"]["OverlayOut"];
type Mark = OverlayData["marks"][number];
type Level = "folder" | "file" | "cluster";

export const OVERLAYS: readonly (readonly [OverlayKind, string])[] = [
  ["none", "Nothing"],
  ["cycles", "Import cycles"],
  ["unused", "Unused code"],
  ["untested", "No test"],
];
const LISTED = 100;

/** What a box says for its mark: "3 of 12 unused", "in an import cycle". */
export function markText(kind: OverlayKind, mark: Mark | undefined, level: Level): string {
  if (!mark) return kind === "cycles" ? "no files" : "no functions";
  if (kind === "cycles" && level === "file") return mark.marked ? "in an import cycle" : "in no cycle";
  const what = kind === "cycles" ? "in a cycle" : kind === "unused" ? "unused" : "with no test";
  return `${num(mark.marked)} of ${num(mark.total)} ${what}`;
}

/** How wide a box's stripe is: none, up to a third marked, up to two thirds, more. */
export function markStep(mark: Mark | undefined): 0 | 1 | 2 | 3 {
  if (!mark || mark.marked === 0) return 0;
  const share = mark.marked / mark.total;
  return share > 2 / 3 ? 3 : share > 1 / 3 ? 2 : 1;
}

/** One line above the drawing: how much is marked in the boxes shown, and what the mark means. */
export function overlaySummary(data: OverlayData, testsFound: number | undefined): string {
  const marked = data.marks.reduce((n, m) => n + m.marked, 0);
  const total = data.marks.reduce((n, m) => n + m.total, 0);
  if (total === 0) return `No ${data.kind === "cycles" ? "files" : "functions"} here.`;
  if (data.kind === "cycles")
    return marked === 0
      ? "No file here is in an import cycle."
      : `${num(marked)} of ${num(total)} files here are in an import cycle: they import each other, directly or through others.`;
  if (data.kind === "unused")
    return marked === 0
      ? "No function here looks unused."
      : `${num(marked)} of ${num(total)} functions here look unused: nothing in the project is seen using them. Check before you delete one.`;
  if (testsFound === 0) return "No tests found in this project yet. Find tests on the Tests screen first.";
  return marked === 0
    ? "Every function here has a linked test."
    : `${num(marked)} of ${num(total)} functions here have no linked test.`;
}

/** The inspector's list for an overlay (VIEW-07): the cycles through the picked box (all of them while none
 * is picked), or the picked file's functions with no use or no test. It stays up while the next folder's
 * marks load, so the drawing beside it keeps its width. */
export function OverlayPanel(props: {
  ws: string;
  kind: Exclude<OverlayKind, "none">;
  data: OverlayData | undefined;
  level: Level;
  selected: string | undefined;
  /** The picked box as it is shown: a cluster's name, not its id. */
  selectedName: string | undefined;
  onFile: (path: string) => void;
}) {
  const { kind, data, level, selected } = props;
  if (kind !== "cycles")
    return (
      <section className="cx-overlay-panel" aria-labelledby="cx-overlay-title">
        <h2 id="cx-overlay-title" className="cx-start-title">
          {kind === "unused" ? "Unused code" : "Functions with no test"}
        </h2>
        {level === "file" && selected !== undefined ? (
          <FileFunctions key={selected} ws={props.ws} kind={kind} path={selected} />
        ) : (
          <p className="cx-faint">
            {level === "file"
              ? "Click a file to list its functions here."
              : `Double-click a ${level} to see its files, then click a file to list its functions here.`}
          </p>
        )}
      </section>
    );
  const cycles = (data?.cycles ?? []).filter((c) => selected === undefined || c.nodes.includes(selected));
  return (
    <section className="cx-overlay-panel" aria-labelledby="cx-overlay-title">
      <h2 id="cx-overlay-title" className="cx-start-title">
        Import cycles
      </h2>
      <p className="cx-faint">
        {!data ? (
          <span className="cx-wait">Loading…</span>
        ) : cycles.length === 0 ? (
          `None${selected === undefined ? " here" : ` through ${props.selectedName}`}.`
        ) : (
          "Each group's files import each other, directly or through others."
        )}
      </p>
      {cycles.slice(0, LISTED).map(({ files }, i) => (
        <section key={files[0]} aria-label={`Cycle ${i + 1}`}>
          <h3 className="cx-overlay-group">
            Cycle {i + 1} · {num(files.length)} files
          </h3>
          <ul className="cx-rel-list">
            {files.slice(0, LISTED).map((f) => (
              <li key={f}>
                <button type="button" className="cx-edge-row cx-mono" onClick={() => props.onFile(f)}>
                  {f}
                </button>
              </li>
            ))}
          </ul>
          {files.length > LISTED && <p className="cx-faint">and {num(files.length - LISTED)} more</p>}
        </section>
      ))}
      {cycles.length > LISTED && (
        <p className="cx-faint">
          and {plural(cycles.length - LISTED, "smaller cycle")}: click a box to list those through it.
        </p>
      )}
    </section>
  );
}

function FileFunctions({ ws, kind, path }: { ws: string; kind: "unused" | "untested"; path: string }) {
  const api = useApi();
  const testsFound = useTestsFound(ws);
  const q = useQuery({
    // Under the keys of the screens that show the same facts, so the same events read them again.
    queryKey: [kind === "unused" ? "stats-health" : "test-gaps", ws, "file", path],
    queryFn: async () => {
      const params = { path: { ws }, query: { prefix: path, limit: LISTED } };
      if (kind === "unused") return must((await api.GET("/api/v1/ws/{ws}/stats/health", { params })).data).unused;
      const gaps = must((await api.GET("/api/v1/ws/{ws}/tests/gaps", { params })).data);
      return { count: gaps.total, items: gaps.items };
    },
  });
  if (q.isError) return <p className="cx-empty">Could not load the functions. {q.error.message}</p>;
  if (!q.data) return null;
  const { count, items } = q.data;
  return (
    <>
      <p className="cx-faint">
        {count === 0
          ? `None in ${path}.`
          : kind === "untested" && testsFound === 0
            ? "No tests found in this project yet. Find tests on the Tests screen first."
            : `${num(count)} in ${path}${count > items.length ? `, the first ${num(items.length)} listed` : ""}:`}
      </p>
      <ul className="cx-rel-list">
        {items.map((s) => (
          <li key={s.id}>
            <Link to="/explorer" search={{ symbol: s.id }} className="cx-edge-row">
              <span className="cx-mono">{s.qualname}</span> <span className="cx-faint">line {s.start_line}</span>
            </Link>
          </li>
        ))}
      </ul>
    </>
  );
}
