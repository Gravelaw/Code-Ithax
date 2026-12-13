import { type ReactNode, useContext, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { RailContext } from "./chrome.ts";
import "./panes.css";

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
      onClick={() => setWidth(wide ? null : window.innerWidth * INSPECTOR.wide)}
    >
      {wide ? "Narrow" : "Widen"}
    </button>
  );
}

/** Main pane, an inspector (left out on screens that have none) and an optional rail list
 * (design/system/Screens.md, "The shell"). The inspector can be made wider, for long code. */
export function Panes({
  title,
  meta,
  children,
  inspector,
  rail,
  quietTitle = false,
}: {
  title: string;
  /** Keep the heading for screen readers only, when the location bar already names what is shown. */
  quietTitle?: boolean;
  meta?: ReactNode;
  children: ReactNode;
  inspector?: ReactNode;
  rail?: ReactNode;
}) {
  const railEl = useContext(RailContext);
  const [width, setWidth] = useInspectorWidth();
  return (
    <>
      <main className={inspector === undefined ? "cx-main cx-main-wide" : "cx-main"} aria-labelledby="cx-title">
        <h1 id="cx-title" className={quietTitle ? "cx-visually-hidden" : "cx-title"}>
          {title}
        </h1>
        {meta && <p className={quietTitle ? "cx-visually-hidden" : "cx-meta"}>{meta}</p>}
        {children}
      </main>
      {inspector !== undefined && <InspectorEdge width={width} setWidth={setWidth} />}
      {inspector !== undefined && (
        <aside className="cx-inspector" aria-label="Inspector">
          <WidenButton width={width} setWidth={setWidth} />
          {inspector}
        </aside>
      )}
      {rail && railEl && createPortal(rail, railEl)}
    </>
  );
}
