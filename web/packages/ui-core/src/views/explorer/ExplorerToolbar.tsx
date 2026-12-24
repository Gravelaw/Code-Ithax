import { type ReactNode, useRef, useState } from "react";
import { ToggleButton } from "react-aria-components";
import { KIND_TAG } from "../../model.ts";
import { ScreenHelp } from "../help/Help.tsx";
import { Segmented } from "../Segmented.tsx";
import { EdgeSample, FAMILY_WORDS, SURE_WORDS } from "./focus/edges.tsx";

export type ViewMode = "graph" | "code" | "split";
export const VIEW_MODES: ViewMode[] = ["graph", "code", "split"];
export type Zoom = "project" | "file" | "function";
export const ZOOMS: Zoom[] = ["project", "file", "function"];

/** One zoom level further in (+ key) or out (− key), staying at the ends. */
export function zoomed(z: Zoom, step: 1 | -1): Zoom {
  return ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, ZOOMS.indexOf(z) + step))] as Zoom;
}

/** The arrows every Explorer graph draws, and the marks its lists use (spec: Zoom levels and edges). */
export function EdgeLegend() {
  return (
    <aside className="cx-edge-legend" aria-label="Legend">
      <dl>
        {SURE_WORDS.map(([sureness, name, words]) => (
          <div key={sureness} className="cx-edge-legend-row">
            <dt>
              <EdgeSample sureness={sureness} />
            </dt>
            <dd>
              {name}: {words}
            </dd>
          </div>
        ))}
        {FAMILY_WORDS.map(([family, kind, words]) => (
          <div key={family} className="cx-edge-legend-row">
            <dt>
              <EdgeSample kind={kind} />
            </dt>
            <dd>{family === "tests" ? words : `${words}; point at a line to read which`}</dd>
          </div>
        ))}
        <div className="cx-edge-legend-row">
          <dt className="cx-mono">~ ?</dt>
          <dd>the same in lists: ~ likely, ? a guess, nothing when sure</dd>
        </div>
        <div className="cx-edge-legend-row">
          <dt className="cx-kind-tag">fn</dt>
          <dd>what it is: {TAG_WORDS}</dd>
        </div>
      </dl>
    </aside>
  );
}

/** Each short kind tag with the kinds it stands for; a tag that is its kind's whole name needs no words. */
const TAG_WORDS = [...new Set(Object.values(KIND_TAG))]
  .map((tag) => {
    const kinds = Object.keys(KIND_TAG).filter((k) => KIND_TAG[k] === tag);
    const words = kinds.map((k) => (k === "module" ? "a whole file" : k.replace("_", " "))).join(" or ");
    return words === tag ? "" : `${tag} ${words}`;
  })
  .filter(Boolean)
  .join(", ");

/** The Filters toggle's words: how many filters narrow the view, and whether disputed calls are shown,
 * so a hidden bar never hides what changes the graph. */
export function filtersLabel(narrowed: number, disputed: boolean): string {
  const parts = [...(narrowed > 0 ? [`${narrowed} on`] : []), ...(disputed ? ["with not confirmed"] : [])];
  return parts.length > 0 ? `Filters · ${parts.join(", ")}` : "Filters";
}

/** The Explorer toolbar (Screens.md "Explorer"), one row: Code, Graph or Split; the zoom level (Project,
 * File, Function; the − and + keys step between them); and Options, which brings out the rest (owner, 2026-12-24):
 * Filters, which shows the filter bar and says how many filters narrow the view (so it stays while any does),
 * the Legend toggle and the saved views. */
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
  disputed,
  children,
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
  /** Whether disputed calls are shown, which adds to the view rather than narrowing it. */
  disputed: boolean;
  /** Tools after the toolbar's own (the saved views). */
  children?: ReactNode;
}) {
  const [more, setMore] = useState(false);
  // Filters or Legend closed while the options are folded goes away: the keyboard stays in the toolbar.
  const options = useRef<HTMLButtonElement>(null);
  const toggle = (set: (open: boolean) => void, stays: boolean) => (open: boolean) => {
    if (!open && !stays) options.current?.focus();
    set(open);
  };
  return (
    <div className="cx-explorer-toolbar" role="toolbar" aria-label="Explorer view">
      <Segmented<ViewMode>
        label="Show"
        value={mode}
        options={[
          ["code", "Code"],
          ["graph", "Graph"],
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
      {(more || filters || narrowed > 0 || disputed) && (
        <ToggleButton
          isSelected={filters}
          onChange={toggle(onFilters, more || narrowed > 0 || disputed)}
          className={
            narrowed > 0 || disputed ? "cx-button cx-filters-toggle cx-filter-on" : "cx-button cx-filters-toggle"
          }
        >
          {filtersLabel(narrowed, disputed)} {filters ? "▾" : "▸"}
        </ToggleButton>
      )}
      {(more || legend) && (
        <ToggleButton isSelected={legend} onChange={toggle(onLegend, more)} className="cx-button">
          Legend {legend ? "▾" : "▸"}
        </ToggleButton>
      )}
      {more && children}
      <ToggleButton ref={options} isSelected={more} onChange={setMore} className="cx-button">
        {more ? "Fewer options" : "Options ▸"}
      </ToggleButton>
      <ScreenHelp screen="Explorer" />
    </div>
  );
}
