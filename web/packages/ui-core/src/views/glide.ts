// Boxes of a drawing glide to new places (design/system/README.md, "Motion"; ADR-98). React draws each frame, so
// lines follow their boxes exactly, and a change in mid-move starts from where the boxes are.
import { useEffect, useState } from "react";
import { eased, motionMs } from "../motion.ts";

export type Spot = { x: number; y: number; w: number; h: number };
export type Spots = ReadonlyMap<string, Spot>;
type Glide = { sig: string; scope: string; from: Spots; to: Spots; t: number };

/** More parts than this go to their places at once: nobody follows so many, and frames would be lost. */
export const MAX_GLIDING = 400;
/** What was not there before fades in over the last part of a move. */
const ARRIVE_AT = 0.55;

const signature = (spots: Spots) => {
  let s = "";
  for (const [id, p] of spots) s += `${id} ${p.x} ${p.y} ${p.w} ${p.h}\n`;
  return s;
};

/** Where everything is at `t` (0 to 1) of a move. A part that is new stands at its place from the start. */
export function between(from: Spots, to: Spots, t: number): Spots {
  if (t >= 1) return to;
  const k = eased(t);
  const mix = (a: number, b: number) => a + (b - a) * k;
  return new Map(
    [...to].map(([id, b]) => {
      const a = from.get(id);
      return [id, a ? { x: mix(a.x, b.x), y: mix(a.y, b.y), w: mix(a.w, b.w), h: mix(a.h, b.h) } : b];
    }),
  );
}

const moves = (from: Spots, to: Spots) =>
  [...to].some(([id, b]) => {
    const a = from.get(id);
    return a !== undefined && (a.x !== b.x || a.y !== b.y || a.w !== b.w || a.h !== b.h);
  });

/** The places to draw now, on the way to `target`, and how visible a part is. Another `scope` (another
 * picture, whose boxes are not these) starts at its places. */
export function useGlide(target: Spots, scope: string): { spots: Spots; opacity: (...ids: string[]) => number } {
  const sig = target.size > MAX_GLIDING ? "" : signature(target);
  const [kept, setKept] = useState<Glide>({ sig, scope, from: target, to: target, t: 1 });
  let g = kept;
  if (g.sig !== sig || g.scope !== scope) {
    const was = between(g.from, g.to, g.t);
    const go = g.scope === scope && sig !== "" && g.sig !== "" && motionMs("duration-graph") > 0 && moves(was, target);
    g = { sig, scope, from: go ? was : target, to: target, t: go ? 0 : 1 };
    setKept(g);
  }
  const moving = g.t < 1;
  useEffect(() => {
    if (!moving) return;
    const ms = motionMs("duration-graph");
    const start = performance.now();
    let frame = requestAnimationFrame(function step(now) {
      const t = ms > 0 ? Math.min(1, Math.max(0, (now - start) / ms)) : 1;
      setKept((k) => (k.sig === sig && k.scope === scope ? { ...k, t } : k));
      if (t < 1) frame = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(frame);
  }, [sig, scope, moving]);
  return {
    // At rest these are the very places given, so what is drawn from them is not drawn again.
    spots: moving ? between(g.from, g.to, g.t) : target,
    opacity: (...ids) =>
      !moving || ids.every((id) => g.from.has(id)) ? 1 : Math.max(0, (g.t - ARRIVE_AT) / (1 - ARRIVE_AT)),
  };
}

/** A number that glides to its new value over `duration-base` (a zoom); at once in another `scope` or while `still`. */
export function useGlideNumber(target: number, scope: string, still: boolean): number {
  const [kept, setKept] = useState({ target, scope, from: target, now: target });
  let g = kept;
  if (g.target !== target || g.scope !== scope) {
    const go = g.scope === scope && !still && motionMs("duration-base") > 0;
    g = { target, scope, from: g.now, now: go ? g.now : target };
    setKept(g);
  }
  const moving = g.now !== target;
  // biome-ignore lint/correctness/useExhaustiveDependencies: `from` is where this move started
  useEffect(() => {
    if (!moving) return;
    const [ms, from, start] = [motionMs("duration-base"), g.from, performance.now()];
    let frame = requestAnimationFrame(function step(at) {
      const t = ms > 0 ? Math.min(1, Math.max(0, (at - start) / ms)) : 1;
      const now = t < 1 ? from + (target - from) * eased(t) : target;
      setKept((k) => (k.target === target && k.scope === scope ? { ...k, now } : k));
      if (t < 1) frame = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(frame);
  }, [target, scope, moving]);
  return g.now;
}
