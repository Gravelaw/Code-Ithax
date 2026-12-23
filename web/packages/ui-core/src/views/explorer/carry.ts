// The card a person clicks becomes the symbol in the middle: it glides there from where it was clicked, so the eye
// keeps hold of it while the lists around it change (ADR-98).
import { type RefObject, useLayoutEffect } from "react";
import { glideFrom, motionMs } from "../../motion.ts";

/** A symbol that takes longer than this to load just appears. */
const WAIT = 1000;
let carried: { id: string; left: number; top: number; at: number } | undefined;

/** Remembers where the card of `id` was when it was clicked. */
export function carry(id: string, el: Element): void {
  const { left, top } = el.getBoundingClientRect();
  carried = { id, left, top, at: performance.now() };
}

/** Glides the card of the symbol in the middle from where its card was clicked, once it is drawn. */
export function useCarried(id: string | undefined, ref: RefObject<HTMLElement | null>): void {
  useLayoutEffect(() => {
    const from = carried;
    if (id === undefined || !ref.current || !from) return;
    carried = undefined; // once, and never for a symbol opened another way
    if (from.id !== id || performance.now() - from.at > WAIT) return;
    const now = ref.current.getBoundingClientRect();
    glideFrom(ref.current, from.left - now.left, from.top - now.top, motionMs("duration-graph"));
  }, [id, ref]);
}
