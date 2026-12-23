import { type ReactNode, type RefObject, useEffect, useRef, useState } from "react";
import { glidePanes, glidePanesNext } from "../motion.ts";
import { ScreenHelp } from "./help/Help.tsx";

const WIDTH_KEY = "codeithax.inspectorWidth";
/** The inspector's default width (the `inspector-width` token) and the widest it is let go, as a share of
 * the window, so the main pane always keeps some room. */
export const INSPECTOR = { min: 360, maxShare: 0.75, step: 40, wide: 0.6 };

function clampWidth(px: number) {
  return Math.round(Math.max(INSPECTOR.min, Math.min(px, window.innerWidth * INSPECTOR.maxShare)));
}

/** The inspector's width, kept between visits; null is the token's default. It is set as the
 * `--inspector-width` variable on the page, which the shell's grid reads. */
function useInspectorWidth(): [number | null, (px: number | null) => void] {
  const [width, setWidth] = useState<number | null>(() => {
    const kept = Number(localStorage.getItem(WIDTH_KEY));
    return kept > 0 ? kept : null;
  });
  useEffect(() => {
    // Kept on a wide window, a width is drawn no wider than this window allows, now and as it changes.
    const apply = () => {
      const style = document.documentElement.style;
      if (width === null) style.removeProperty("--inspector-width");
      else style.setProperty("--inspector-width", `${clampWidth(width)}px`);
    };
    apply();
    window.addEventListener("resize", apply);
    return () => window.removeEventListener("resize", apply);
  }, [width]);
  return [
    width,
    (px) => {
      const next = px === null ? null : clampWidth(px);
      if (next === null || next <= INSPECTOR.min) localStorage.removeItem(WIDTH_KEY);
      else localStorage.setItem(WIDTH_KEY, String(next));
      setWidth(next === null || next <= INSPECTOR.min ? null : next);
    },
  ];
}

/** Drag, or arrow keys, on the inspector's left edge (drawn over it in the shell's grid); a button in the
 * inspector widens it to most of the window and back. */
function InspectorEdge({ width, setWidth }: { width: number | null; setWidth: (px: number | null) => void }) {
  const current = width ?? INSPECTOR.min;
  return (
    // biome-ignore lint/a11y/useSemanticElements: a focusable splitter is the ARIA window-splitter pattern
    <div
      className="cx-inspector-edge"
      role="separator"
      aria-orientation="vertical"
      aria-label="Inspector width"
      aria-valuemin={INSPECTOR.min}
      aria-valuemax={Math.round(window.innerWidth * INSPECTOR.maxShare)}
      aria-valuenow={current}
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft") setWidth(current + INSPECTOR.step);
        else if (e.key === "ArrowRight") setWidth(current - INSPECTOR.step);
        else if (e.key === "Home") setWidth(null);
        else return;
        e.preventDefault();
      }}
      onPointerDown={(e) => {
        e.preventDefault();
        const startX = e.clientX;
        const move = (m: PointerEvent) => setWidth(current + (startX - m.clientX));
        const up = () => {
          window.removeEventListener("pointermove", move);
          window.removeEventListener("pointerup", up);
        };
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", up);
      }}
      onDoubleClick={() => setWidth(null)}
    />
  );
}

function WidenButton({ width, setWidth }: { width: number | null; setWidth: (px: number | null) => void }) {
  const wide = width !== null && width >= window.innerWidth * INSPECTOR.wide - 1;
  return (
    <button
      type="button"
      className="cx-link cx-inspector-widen"
      aria-pressed={wide}
      onClick={() => glidePanes(() => setWidth(wide ? null : window.innerWidth * INSPECTOR.wide))}
    >
      {wide ? "Narrow" : "Widen"}
    </button>
  );
}

/** Whether a pane is open, kept in this browser between visits (open unless the person closed it). */
export function usePaneOpen(key: string): [boolean, (open: boolean) => void] {
  const [open, setOpen] = useState(() => localStorage.getItem(key) !== "0");
  return [
    open,
    (next) => {
      if (next) localStorage.removeItem(key);
      else localStorage.setItem(key, "0");
      setOpen(next);
    },
  ];
}

export const SIDE_OPEN_KEY = "codeithax.sideOpen";
export const INSPECTOR_OPEN_KEY = "codeithax.inspectorOpen";

/** A window-with-a-bar glyph: the bar on the side of the pane the button opens or closes. */
export function PaneGlyph({ side }: { side: "left" | "right" }) {
  const x = side === "left" ? 6 : 10;
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true" focusable="false">
      <rect x="1.5" y="2.5" width="13" height="11" rx="2" stroke="currentColor" />
      <path d={`M${x} 2.5v11`} stroke="currentColor" />
    </svg>
  );
}

/** The button that closes a pane to a narrow strip and opens it again (like a chat app's sidebar). */
export function PaneToggle({
  label,
  open,
  onOpen,
  controls,
  side,
}: {
  label: string;
  open: boolean;
  onOpen: (open: boolean) => void;
  controls: string;
  side: "left" | "right";
}) {
  const words = `${open ? "Hide" : "Show"} ${label}`;
  return (
    <button
      type="button"
      className="cx-icon-button cx-pane-toggle"
      aria-label={words}
      title={words}
      aria-expanded={open}
      aria-controls={controls}
      onClick={() => glidePanes(() => onOpen(!open))}
    >
      <PaneGlyph side={side} />
    </button>
  );
}

/** A screen's own list beside the main pane (the Files pane): its heading, its own tools (Files' Sync)
 * and a button that folds it to a strip, so the main pane can take the room. */
function SidePane({ label, tools, children }: { label: string; tools?: ReactNode; children: ReactNode }) {
  const [open, setOpen] = usePaneOpen(SIDE_OPEN_KEY);
  return (
    <aside className={open ? "cx-side" : "cx-side cx-pane-collapsed"} aria-label={label}>
      <div className="cx-pane-head">
        {open && <h2 className="cx-pane-title">{label}</h2>}
        <span className="cx-pane-tools">
          {open && tools}
          <PaneToggle label={label.toLowerCase()} open={open} onOpen={setOpen} controls="cx-side-body" side="left" />
        </span>
      </div>
      <div id="cx-side-body" className="cx-side-body" hidden={!open}>
        {children}
      </div>
    </aside>
  );
}

/** At this width and under, the browser app's shell stacks the panes and the page scrolls (shell.css), so the
 * inspector can be far below the list that fills it. */
const STACKED = "(max-width: 900px)";
export const isStacked = () => window.matchMedia?.(STACKED).matches ?? false;

/** Brings what was picked into view: the main pane's own part for it when that is under the list, else the
 * inspector when the panes are stacked. */
function showPick(own: HTMLElement | null | undefined, inspector: HTMLElement | null) {
  const list = own?.previousElementSibling;
  if (!own || !list) {
    if (isStacked()) inspector?.scrollIntoView({ block: "nearest" });
  } else if (list.getBoundingClientRect().bottom <= own.getBoundingClientRect().top)
    own.scrollIntoView({ block: "start" }); // its top: what it shows below (a path) may still be loading
}

/** Main pane, an inspector (left out on screens that have none) and an optional list of the screen's own
 * beside the main pane (design/system/Screens.md, "The shell"). The inspector can be made wider, for long
 * code, and folded to a strip; so can the side list. */
export function Panes({
  title,
  meta,
  children,
  inspector,
  side,
  quietTitle = false,
  inspectorFor,
  askedTab,
  foldInspector = false,
  picked,
  pickedIn,
  pickedReady = true,
}: {
  /** The row picked in the main pane's list, shown in the inspector: with the panes stacked, picking another
   * scrolls the inspector into view. A screen that keeps the pick in its URL navigates with
   * `resetScroll: false`, or the router would then take the page to its top. Left out on screens whose main pane shows the pick itself. */
  picked?: string;
  /** Where the main pane itself shows the pick (an error's headline and path): scrolled to instead of the
   * inspector, in a window of any width where it lies under the list before it, not beside it. */
  pickedIn?: RefObject<HTMLElement | null>;
  /** Whether that part shows the new pick already: until its data is there, there is nothing to scroll to. */
  pickedReady?: boolean;
  /** What the inspector shows (the open symbol and tab): a folded inspector opens when it changes, so a
   * symbol or tab link is never opened out of sight. */
  inspectorFor?: string;
  /** The tab a link asks for, with its symbol. While `foldInspector` is on only this opens the inspector. */
  askedTab?: string;
  /** Start with the inspector folded, for a main pane that needs its width (the Explorer's Split): opened, it
   * stays open until the screen or the view changes, and the fold kept for other views is left as it was. */
  foldInspector?: boolean;
  title: string;
  /** Keep the heading for screen readers only, when the location bar already names what is shown. The screen
   * then puts its ScreenHelp in its own toolbar. */
  quietTitle?: boolean;
  meta?: ReactNode;
  children: ReactNode;
  inspector?: ReactNode;
  /** The screen's own list, left of the main pane, under its name (the Explorer's "Files"). */
  side?: { label: string; content: ReactNode; tools?: ReactNode };
}) {
  const [width, setWidth] = useInspectorWidth();
  const kept = usePaneOpen(INSPECTOR_OPEN_KEY);
  // A link that asks for a tab (`?view=split&tab=run`) shows it from the start.
  const folded = useState(foldInspector && askedTab !== undefined);
  const [open, setOpen] = foldInspector ? folded : kept;
  const setFolded = folded[1];
  const was = useRef({ inspectorFor, askedTab, foldInspector });
  useEffect(() => {
    const before = was.current;
    was.current = { inspectorFor, askedTab, foldInspector };
    const newTab = askedTab !== undefined && askedTab !== before.askedTab;
    // Another view starts folded, unless the same step asked for a tab too.
    if (foldInspector !== before.foldInspector) setFolded(newTab);
    if (foldInspector ? newTab : inspectorFor !== undefined && inspectorFor !== before.inspectorFor)
      glidePanesNext(() => setOpen(true));
  }, [inspectorFor, askedTab, foldInspector, setOpen]);
  const pane = useRef<HTMLElement>(null);
  const shownPick = useRef(picked); // a deep link opens at the top of the page
  useEffect(() => {
    if (picked === shownPick.current || (picked !== undefined && !pickedReady)) return;
    shownPick.current = picked;
    if (picked !== undefined) showPick(pickedIn?.current, pane.current);
  }, [picked, pickedIn, pickedReady]);
  const main = useRef<HTMLElement>(null);
  useEffect(() => {
    // Picking the row that is picked already changes nothing above, yet its inspector can be out of sight.
    const el = main.current;
    if (picked === undefined || !el) return;
    const again = (e: MouseEvent) => {
      const button = e.target instanceof Element ? e.target.closest("button") : null;
      if (button?.closest('[aria-current="true"]')) showPick(pickedIn?.current, pane.current);
    };
    el.addEventListener("click", again);
    return () => el.removeEventListener("click", again);
  }, [picked, pickedIn]);
  return (
    <>
      {side && (
        <SidePane label={side.label} tools={side.tools}>
          {side.content}
        </SidePane>
      )}
      <main
        ref={main}
        id="cx-main"
        tabIndex={-1} // where the shell's Skip to content goes
        className={inspector === undefined ? "cx-main cx-main-wide" : "cx-main"}
        aria-labelledby="cx-title"
      >
        {quietTitle ? (
          <h1 id="cx-title" className="cx-visually-hidden">
            {title}
          </h1>
        ) : (
          <div className="cx-title-row">
            <h1 id="cx-title" className="cx-title">
              {title}
            </h1>
            <ScreenHelp screen={title} />
          </div>
        )}
        {meta && <p className={quietTitle ? "cx-visually-hidden" : "cx-meta"}>{meta}</p>}
        {children}
      </main>
      {inspector !== undefined && open && <InspectorEdge width={width} setWidth={setWidth} />}
      {inspector !== undefined && (
        <aside ref={pane} className={open ? "cx-inspector" : "cx-inspector cx-pane-collapsed"} aria-label="Inspector">
          <div className="cx-pane-head">
            <PaneToggle label="inspector" open={open} onOpen={setOpen} controls="cx-inspector-body" side="right" />
            {open && <WidenButton width={width} setWidth={setWidth} />}
          </div>
          <div id="cx-inspector-body" hidden={!open}>
            {inspector}
          </div>
        </aside>
      )}
    </>
  );
}
