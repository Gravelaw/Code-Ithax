// Motion that CSS alone cannot do (design/system/README.md, "Motion"). Every duration is a token read from
// the page, so reduced motion and key presses, which set the tokens to 0 (base.css), turn it off here too.
import { flushSync } from "react-dom";

type Duration = "duration-fast" | "duration-base" | "duration-move" | "duration-graph";

/** A duration token in milliseconds as the page has it now: 0 when motion is off, or no styles are loaded. */
export function motionMs(token: Duration): number {
  const text = getComputedStyle(document.documentElement).getPropertyValue(`--${token}`).trim();
  const n = Number.parseFloat(text);
  if (!Number.isFinite(n)) return 0;
  return text.endsWith("ms") ? n : n * 1000; // a build may write 240ms as .24s
}

/** Marks on the page, for base.css, whether the person last used the keyboard or the pointer. */
function watchInput(): void {
  const root = document.documentElement;
  const keys = (e: KeyboardEvent) => {
    if (!["Shift", "Control", "Alt", "Meta"].includes(e.key)) root.dataset.input = "keys";
  };
  const pointer = () => {
    if (root.dataset.input) delete root.dataset.input;
  };
  window.addEventListener("keydown", keys, true);
  window.addEventListener("pointerdown", pointer, true);
  window.addEventListener("pointermove", pointer, { capture: true, passive: true });
}
if (typeof window !== "undefined") watchInput();

const easeMove = () =>
  getComputedStyle(document.documentElement).getPropertyValue("--ease-move").trim() || "ease-in-out";

/** Moves an element from where it was to where it is now. Drawn by the compositor: nothing is laid out again. */
export function glideFrom(el: Element, dx: number, dy: number, duration: number): Animation | undefined {
  if (duration <= 0 || (Math.abs(dx) < 1 && Math.abs(dy) < 1)) return undefined;
  return el.animate?.([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], {
    duration,
    easing: easeMove(),
  });
}

/** The slide under way: another fold starts from where the panes are on the screen, and takes its place. */
let sliding: Animation[] = [];
const PANES = ".cx-nav, .cx-side, .cx-main, .cx-inspector";

/** Folds or opens a pane: the panes take their new sizes at once and slide sideways to their new places, so
 * a large drawing is laid out once, not on every frame. */
export function glidePanes(change: () => void): void {
  const duration = motionMs("duration-move");
  if (duration <= 0) {
    for (const s of sliding) s.cancel(); // motion went off, or a key was pressed, in mid-slide
    sliding = [];
    change();
    return;
  }
  const was = [...document.querySelectorAll(PANES)].map((el) => ({ el, box: el.getBoundingClientRect() }));
  for (const s of sliding) s.cancel();
  flushSync(change);
  const started: (Animation | undefined)[] = [];
  for (const { el, box } of was) {
    const now = el.getBoundingClientRect();
    if (now.width === 0) continue; // folded away: the panes beside it slide over its place
    // One that was folded away comes in from the edge of the window.
    const dx = box.width === 0 ? -now.width : box.left - now.left;
    started.push(glideFrom(el, dx, 0, duration));
    // The room a folding inspector leaves is uncovered as its strip slides over it, not before.
    const grown = now.right - box.right;
    if (dx === 0 && grown > 1)
      started.push(
        el.animate?.([{ clipPath: `inset(0 ${grown}px 0 0)` }, { clipPath: "inset(0)" }], {
          duration,
          easing: easeMove(),
        }),
      );
  }
  sliding = started.filter((a) => a !== undefined);
}

/** `glidePanes` for a change found in an effect, where React does not let the page be drawn again at once. */
export function glidePanesNext(change: () => void): void {
  if (motionMs("duration-move") > 0) queueMicrotask(() => glidePanes(change));
  else change();
}

/** A cubic slow start and end, near `ease-move`, for what is drawn frame by frame. */
export const eased = (t: number) => (t < 0.5 ? 4 * t ** 3 : 1 - (2 - 2 * t) ** 3 / 2);
