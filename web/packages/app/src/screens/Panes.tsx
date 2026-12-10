import { type ReactNode, useContext } from "react";
import { createPortal } from "react-dom";
import { RailContext } from "../shell/Shell.tsx";

/** Main pane, an inspector (left out on screens that have none) and an optional rail list
 * (design/system/Screens.md, "The shell"). */
export function Panes({
  title,
  meta,
  children,
  inspector,
  rail,
}: {
  title: string;
  meta?: ReactNode;
  children: ReactNode;
  inspector?: ReactNode;
  rail?: ReactNode;
}) {
  const railEl = useContext(RailContext);
  return (
    <>
      <main className={inspector === undefined ? "cx-main cx-main-wide" : "cx-main"} aria-labelledby="cx-title">
        <h1 id="cx-title" className="cx-title">
          {title}
        </h1>
        {meta && <p className="cx-meta">{meta}</p>}
        {children}
      </main>
      {inspector !== undefined && (
        <aside className="cx-inspector" aria-label="Inspector">
          {inspector}
        </aside>
      )}
      {rail && railEl && createPortal(rail, railEl)}
    </>
  );
}
