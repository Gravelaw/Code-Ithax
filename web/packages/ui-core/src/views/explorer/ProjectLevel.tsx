import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ToggleButton } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { DependencyTable } from "../overview/DependencyTable.tsx";
import { folderFilesKey } from "../overview/key.ts";
import { fitLabel } from "../overview/label.ts";
import { BOX, layout } from "../overview/layout.ts";
import "../overview/overview.css";
import { ScrollCanvas } from "../ScrollCanvas.tsx";

const PAD = 24;
/** As many files as the Overview lists when a folder box opens. */
const DIRECT_LIMIT = 2000;
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const edgeWidth = (count: number) => Math.min(1 + Math.log2(count), 6);

/** The folder a file is in ("" for the project root). */
export const folderOf = (path: string) => (path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "");

/** The Explorer's Project zoom level (spec: Zoom levels and edges): the files of the folder that holds the
 * symbol in focus, as boxes, with one edge per pair of files and the number of uses on it. Its own file is
 * marked; clicking it goes back in to the File level, clicking another file opens that file's summary. */
export function ProjectLevel({ ws, path, onOpen }: { ws: string; path: string; onOpen: (file: string) => void }) {
  const api = useApi();
  const prefix = folderOf(path);
  const [asTable, setAsTable] = useState(false);
  // The same query, under the same key, as the Overview's view of one folder's own files.
  const graph = useQuery({
    queryKey: folderFilesKey(ws, prefix),
    queryFn: async () => {
      const data = must(
        (
          await api.GET("/api/v1/ws/{ws}/graph/modules", {
            params: { path: { ws }, query: { prefix, level: "file", min_confidence: "low", limit: DIRECT_LIMIT } },
          })
        ).data,
      );
      const own = (id: string) =>
        prefix ? id.startsWith(`${prefix}/`) && !id.slice(prefix.length + 1).includes("/") : !id.includes("/");
      return { ...data, nodes: data.nodes.filter((n) => own(n.id)) };
    },
  });
  const drawn = graph.data ? layout(graph.data.nodes, graph.data.edges) : undefined;
  const at = new Map((drawn?.placed ?? []).map((p) => [p.id, p]));
  const name = (id: string) => (prefix ? id.slice(prefix.length + 1) : id);
  return (
    <section className="cx-level" aria-label="Project level">
      <p className="cx-faint">
        Files in {prefix || "the project root"} · numbers are uses between two files. Click {name(path)} or press + to
        go back in.
      </p>
      <ToggleButton isSelected={asTable} onChange={setAsTable} className="cx-button cx-level-table">
        {asTable ? "Show as graph" : "Show as table"}
      </ToggleButton>
      {graph.isError && <p className="cx-empty">Could not load the files around this one. {graph.error.message}</p>}
      {drawn && asTable && drawn.links.length === 0 && <p className="cx-empty">No dependencies between these files.</p>}
      {drawn && asTable && drawn.links.length > 0 && (
        <DependencyTable links={drawn.links} name={name} onOpen={onOpen} />
      )}
      {drawn && !asTable && (
        <ScrollCanvas label={`Files in ${prefix || "the project root"}`}>
          <svg width={drawn.width + PAD * 2} height={drawn.height + PAD * 2}>
            <title>{`${drawn.placed.length} files and ${drawn.links.length} dependencies`}</title>
            <defs>
              <marker
                id="cx-level-arrow"
                viewBox="0 0 8 8"
                refX="7"
                refY="4"
                markerUnits="userSpaceOnUse"
                markerWidth="8"
                markerHeight="8"
                orient="auto"
              >
                <path d="M0 0 L8 4 L0 8 z" className="cx-mk" />
              </marker>
            </defs>
            <g transform={`translate(${PAD} ${PAD})`}>
              {drawn.links.map((l) => {
                const a = at.get(l.src);
                const b = at.get(l.dst);
                if (!a || !b) return null;
                const [x1, y1, x2, y2] = [a.x + BOX.w, a.y + BOX.h / 2, b.x, b.y + BOX.h / 2];
                const bend = l.back ? BOX.h * 2 : 0;
                const hot = l.src === path || l.dst === path;
                return (
                  <path
                    key={`${l.src}>${l.dst}`}
                    d={`M${x1} ${y1} C${x1 + 60} ${y1 + bend}, ${x2 - 60} ${y2 + bend}, ${x2} ${y2}`}
                    className={`cx-mod-edge${hot ? " cx-mod-edge-sel" : ""}`}
                    strokeWidth={edgeWidth(l.count)}
                    markerEnd="url(#cx-level-arrow)"
                  >
                    <title>{`${name(l.src)} uses ${name(l.dst)}: ${l.count} (${l.kinds.join(", ")})`}</title>
                  </path>
                );
              })}
              {/* After every line, so that no line runs over a number. */}
              {drawn.links.map((l) => {
                const a = at.get(l.src);
                const b = at.get(l.dst);
                if (!a || !b) return null;
                const y = (a.y + b.y + BOX.h) / 2 + (l.back ? BOX.h * 1.5 : 0) - 4;
                return (
                  <text key={`${l.src}>${l.dst}`} x={(a.x + BOX.w + b.x) / 2} y={y} className="cx-level-count">
                    {l.count}
                  </text>
                );
              })}
              {drawn.placed.map((n) => (
                <foreignObject key={n.id} x={n.x} y={n.y} width={BOX.w} height={BOX.h}>
                  <button
                    type="button"
                    className={n.id === path ? "cx-mod cx-mod-sel" : "cx-mod"}
                    aria-current={n.id === path ? "true" : undefined}
                    onClick={() => onOpen(n.id)}
                  >
                    {/* Named by what it shows (WCAG 2.5.3); aria-current marks the symbol's own file. */}
                    <span className="cx-mod-name">
                      <bdi>{fitLabel(name(n.id))}</bdi>
                    </span>{" "}
                    <span className="cx-mod-meta">{plural(n.symbols, "symbol")}</span>
                  </button>
                </foreignObject>
              ))}
            </g>
          </svg>
        </ScrollCanvas>
      )}
      {graph.data?.truncated && (
        <p className="cx-faint">
          This folder has more files than can be drawn; those with the fewest symbols are left out.
        </p>
      )}
    </section>
  );
}
