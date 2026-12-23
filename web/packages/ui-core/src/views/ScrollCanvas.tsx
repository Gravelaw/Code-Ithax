import { type ReactNode, useLayoutEffect, useRef, useState } from "react";

/** Which sides of a scrolling box hold more than it shows, from its sizes and scroll position. ``margin`` is the
 * empty edge the drawing keeps around itself, as drawn: with only that out of sight on the right, nothing is. */
export function hiddenSides(
  el: { scrollLeft: number; clientWidth: number; scrollWidth: number },
  margin = 0,
): { left: boolean; right: boolean } {
  return { left: el.scrollLeft > 1, right: el.scrollLeft + el.clientWidth < el.scrollWidth - Math.max(margin, 1) };
}

/** What to say above a drawing wider than its pane, or nothing when it fits. */
export function moreText(more: { left: boolean; right: boolean }): string | undefined {
  if (more.right)
    return "The drawing is wider than this pane: scroll sideways (Shift and the mouse wheel, or the arrow keys once it has focus) to see the rest, or choose Show as table.";
  if (more.left) return "Scrolled sideways: scroll back to the left for the start of the drawing.";
  return undefined;
}

/** The box a graph is drawn in (`cx-overview-canvas`), which scrolls when the graph is larger than the pane.
 * Beta run: a wide Overview scrolled sideways with no sign that it went on. Above a drawing wider than the
 * box, a line says so; the side that goes on is shaded; and the box takes keyboard focus, so arrow keys
 * scroll it. */
export function ScrollCanvas({ label, margin, children }: { label: string; margin: number; children: ReactNode }) {
  const ref = useRef<HTMLElement>(null);
  const [more, setMore] = useState({ left: false, right: false });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const check = () =>
      setMore((was) => {
        const now = hiddenSides(el, margin);
        return now.left === was.left && now.right === was.right ? was : now;
      });
    check();
    el.addEventListener("scroll", check, { passive: true });
    const resized = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(check);
    resized?.observe(el);
    if (el.firstElementChild) resized?.observe(el.firstElementChild);
    return () => {
      el.removeEventListener("scroll", check);
      resized?.disconnect();
    };
  });
  const text = moreText(more);
  const cls = ["cx-overview-canvas", more.left ? "cx-more-left" : "", more.right ? "cx-more-right" : ""];
  return (
    <>
      {text && <p className="cx-faint cx-canvas-more">{text}</p>}
      {/* biome-ignore lint/a11y/noNoninteractiveTabindex: a scrolling region takes focus so keys can scroll it */}
      <figure ref={ref} tabIndex={0} className={cls.filter(Boolean).join(" ")} aria-label={label}>
        {children}
      </figure>
    </>
  );
}
