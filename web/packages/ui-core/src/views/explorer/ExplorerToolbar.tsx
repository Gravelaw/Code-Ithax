import { ToggleButton } from "react-aria-components";
import { Segmented } from "./FocusGraph.tsx";
import "./focus/focus.css";

export type ViewMode = "graph" | "code" | "split";
export type Zoom = "project" | "file" | "function";
export const ZOOMS: Zoom[] = ["project", "file", "function"];

/** One zoom level further in (+) or out (−), staying at the ends. */
export function zoomed(z: Zoom, step: 1 | -1): Zoom {
  return ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, ZOOMS.indexOf(z) + step))] as Zoom;
}

// The edge table of the spec ("Zoom levels and edges"), in the words of the design system's EdgeLegend.
const EDGES: [string, string][] = [
  ["calls", "calls · arrow points to the function being called"],
  ["reads", "reads a value (constant, variable, argument) · open dot"],
  ["writes", "writes a value · filled dot"],
  ["tests", "tests or covers · short bar at the symbol under test"],
  ["inherits", "inherits or overrides · hollow triangle at the parent"],
  ["imports", "imports or uses a library · open arrow"],
  ["references", "any other use · no marker"],
];

/** The edge styles and confidence marks every Explorer graph draws (spec: Zoom levels and edges). */
export function EdgeLegend() {
  return (
    <aside className="cx-edge-legend" aria-label="Legend">
      <dl>
        {EDGES.map(([kind, words]) => (
          <div key={kind} className="cx-edge-legend-row">
            <dt>
              <svg width="36" height="10" aria-hidden="true">
                <path d="M2 5 L34 5" className={`cx-fedge cx-fedge-${kind}`} />
              </svg>
            </dt>
            <dd>{words}</dd>
          </div>
        ))}
        <div className="cx-edge-legend-row">
          <dt className="cx-mono">~ ?</dt>
          <dd>medium and low confidence; high has no mark. A low edge is also drawn thinner.</dd>
        </div>
        <div className="cx-edge-legend-row">
          <dt className="cx-kind-tag">fn</dt>
          <dd>kind: fn, class, const, var, attr, test</dd>
        </div>
      </dl>
    </aside>
  );
}

/** The Explorer toolbar (Screens.md "Explorer"): Graph, Code or Split; the zoom control (− and + step
 * between Project, File and Function); and the Legend toggle. */
export function ExplorerToolbar({
  mode,
  onMode,
  zoom,
  onZoom,
  legend,
  onLegend,
}: {
  mode: ViewMode;
  onMode: (m: ViewMode) => void;
  zoom: Zoom;
  onZoom: (z: Zoom) => void;
  legend: boolean;
  onLegend: (open: boolean) => void;
}) {
  return (
    <div className="cx-explorer-toolbar" role="toolbar" aria-label="Explorer view">
      <Segmented<ViewMode>
        label="Show"
        value={mode}
        options={[
          ["graph", "Graph"],
          ["code", "Code"],
          ["split", "Split"],
        ]}
        onChange={onMode}
      />
      <span className="cx-zoom">
        <button
          type="button"
          className="cx-button"
          aria-label="Zoom out"
          title="Zoom out (−)"
          disabled={mode === "code" || zoom === "project"}
          onClick={() => onZoom(zoomed(zoom, -1))}
        >
          −
        </button>
        <button
          type="button"
          className="cx-button"
          aria-label="Zoom in"
          title="Zoom in (+)"
          disabled={mode === "code" || zoom === "function"}
          onClick={() => onZoom(zoomed(zoom, 1))}
        >
          +
        </button>
      </span>
      {mode !== "code" && (
        <Segmented<Zoom>
          label="Zoom level"
          value={zoom}
          options={[
            ["project", "Project"],
            ["file", "File"],
            ["function", "Function"],
          ]}
          onChange={onZoom}
        />
      )}
      <ToggleButton isSelected={legend} onChange={onLegend} className="cx-button cx-legend-toggle">
        Legend {legend ? "▾" : "▸"}
      </ToggleButton>
    </div>
  );
}
