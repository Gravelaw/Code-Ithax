import type { ReactNode } from "react";

/** Main pane and inspector (design/system/Screens.md, "The shell"). */
export function Panes({
  title,
  meta,
  children,
  inspector,
}: {
  title: string;
  meta?: ReactNode;
  children: ReactNode;
  inspector: ReactNode;
}) {
  return (
    <>
      <main className="cx-main" aria-labelledby="cx-title">
        <h1 id="cx-title" className="cx-title">
          {title}
        </h1>
        {meta && <p className="cx-meta">{meta}</p>}
        {children}
      </main>
      <aside className="cx-inspector" aria-label="Inspector">
        {inspector}
      </aside>
    </>
  );
}
