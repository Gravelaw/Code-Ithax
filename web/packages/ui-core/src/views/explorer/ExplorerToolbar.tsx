import { ToggleButton } from "react-aria-components";
import { Segmented } from "./FocusGraph.tsx";
import "./focus/focus.css";

export type ViewMode = "graph" | "code" | "split";
export type Zoom = "project" | "file" | "function";
export const ZOOMS: Zoom[] = ["project", "file", "function"];

/** One zoom level further in (+ key) or out (− key), staying at the ends. */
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

/** The Explorer toolbar (Screens.md "Explorer"), one row: Graph, Code or Split; the zoom level (Project,
 * File, Function; the − and + keys step between them); Filters, which shows the filter bar and says how
 * many filters narrow the view; and the Legend toggle. */
export function ExplorerToolbar({
  mode,
  onMode,
  zoom,
  onZoom,
  legend,
  onLegend,
  filters,
  onFilters,
  narrowed,
}: {
  mode: ViewMode;
  onMode: (m: ViewMode) => void;
  zoom: Zoom;
  onZoom: (z: Zoom) => void;
  legend: boolean;
  onLegend: (open: boolean) => void;
  filters: boolean;
  onFilters: (open: boolean) => void;
  /** How many filters narrow the view. */
  narrowed: number;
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
      <ToggleButton
        isSelected={filters}
        onChange={onFilters}
        className={narrowed > 0 ? "cx-button cx-filters-toggle cx-filter-on" : "cx-button cx-filters-toggle"}
      >
        {narrowed > 0 ? `Filters · ${narrowed} on` : "Filters"} {filters ? "▾" : "▸"}
      </ToggleButton>
      <ToggleButton isSelected={legend} onChange={onLegend} className="cx-button">
        Legend {legend ? "▾" : "▸"}
      </ToggleButton>
    </div>
  );
}
