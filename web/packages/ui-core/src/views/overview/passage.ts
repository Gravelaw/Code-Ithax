// Opening a box of the Overview, and going back, as one passage: the opened box grows into the drawing of what it
// holds, and going back that drawing shrinks into its box again, so the reader sees where they went (ADR-98).
// The drawing that is left stays as a picture on top of the page, since its own part is gone at once.
import { motionMs } from "../../motion.ts";

/** A drawing with more boxes than this is not copied: the copy would take longer than the passage. */
export const MAX_COPIED = 300;
/** A new drawing that takes longer than this comes in on its own. */
const WAIT = 1000;

type Passage = { ghost: HTMLElement | undefined; box: DOMRect | undefined; into: string | undefined; timer: number };
let open: Passage | undefined;

/** Drops the picture of the drawing that was left, also one on its way out. */
export function endPassage(): void {
  window.clearTimeout(open?.timer);
  open = undefined;
  for (const ghost of document.querySelectorAll(".cx-passage")) ghost.remove();
}

const boxIn = (figure: HTMLElement, id: string) =>
  [...figure.querySelectorAll<HTMLElement>("[data-box]")].find((el) => el.dataset.box === id);

function picture(figure: HTMLElement): HTMLElement {
  const at = figure.getBoundingClientRect();
  const seen = figure.closest(".cx-main")?.getBoundingClientRect() ?? at;
  const ghost = figure.cloneNode(true) as HTMLElement;
  ghost.classList.add("cx-passage");
  ghost.inert = true;
  ghost.removeAttribute("tabindex");
  ghost.setAttribute("aria-hidden", "true");
  Object.assign(ghost.style, {
    left: `${at.left}px`,
    top: `${at.top}px`,
    width: `${at.width}px`,
    height: `${at.height}px`,
    // Only the part that was in view, never over the bars around the main pane.
    clipPath: `inset(${Math.max(0, seen.top - at.top)}px 0 ${Math.max(0, at.bottom - seen.bottom)}px 0)`,
  });
  document.body.append(ghost);
  ghost.scrollTo?.(figure.scrollLeft, figure.scrollTop);
  return ghost;
}

/** The drawing is about to be replaced: `from` is the box that was opened, `into` the box to shrink into. */
export function leave(figure: HTMLElement | null | undefined, way: { from?: string; into?: string } = {}): void {
  endPassage();
  if (!figure || motionMs("duration-graph") <= 0) return;
  const copied = figure.querySelectorAll("[data-box]").length <= MAX_COPIED;
  open = {
    box: way.from === undefined ? undefined : boxIn(figure, way.from)?.getBoundingClientRect(),
    into: way.into,
    ghost: copied ? picture(figure) : undefined,
    timer: window.setTimeout(endPassage, WAIT),
  };
}

/** The transform that puts `whole` where `part` is. */
export function onto(part: DOMRect, whole: { left: number; top: number; width: number }): string {
  const scale = part.width / whole.width;
  return `translate(${part.left - whole.left}px, ${part.top - whole.top}px) scale(${scale})`;
}

/** The new drawing is on the page. */
export function arrive(figure: HTMLElement | null | undefined): void {
  const way = open;
  const svg = figure?.querySelector("svg");
  if (!way || !figure || !svg) return;
  window.clearTimeout(way.timer);
  open = undefined;
  const style = getComputedStyle(document.documentElement);
  const easing = style.getPropertyValue("--ease-move").trim() || "ease-in-out";
  const [slow, quick] = [motionMs("duration-graph"), motionMs("duration-base")];
  const at = figure.getBoundingClientRect();
  const frame = { left: at.left, top: at.top, width: Math.min(at.width, svg.getBoundingClientRect().width) };
  if (way.box && frame.width > 0)
    svg.animate?.(
      [
        { transform: onto(way.box, frame), transformOrigin: "0 0", opacity: 0 },
        { opacity: 1, offset: 0.5 },
        { transform: "none", transformOrigin: "0 0", opacity: 1 },
      ],
      { duration: slow, easing },
    );
  else svg.animate?.([{ opacity: 0 }, { opacity: 1 }], { duration: quick, easing });
  const { ghost } = way;
  if (!ghost) return;
  const target = way.into === undefined ? undefined : boxIn(figure, way.into)?.getBoundingClientRect();
  const last = target ? { transform: onto(target, ghost.getBoundingClientRect()), opacity: 0 } : { opacity: 0 };
  const leaving = ghost.animate?.([{ transform: "none", opacity: 1 }, last], {
    duration: target ? slow : quick,
    easing,
    fill: "forwards",
  });
  if (leaving) leaving.onfinish = () => ghost.remove();
  else ghost.remove();
}
