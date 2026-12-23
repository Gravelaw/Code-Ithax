import { eased } from "@codeithax/ui-core/motion.ts";
import { between, MAX_GLIDING, type Spots, useGlide, useGlideNumber } from "@codeithax/ui-core/views/glide.ts";
import { cleanup, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { withMotion } from "./frames.ts";

afterEach(cleanup);

const at = (xs: Record<string, number>): Spots =>
  new Map(Object.entries(xs).map(([id, x]) => [id, { x, y: 0, w: 10, h: 10 }]));
const xs = (spots: Spots) => Object.fromEntries([...spots].map(([id, s]) => [id, s.x]));

describe("glide", () => {
  it("starts and ends slowly, and passes the middle halfway", () => {
    expect([0, 0.5, 1].map(eased)).toEqual([0, 0.5, 1]);
    expect(eased(0.1)).toBeLessThan(0.1);
    expect(eased(0.9)).toBeGreaterThan(0.9);
  });

  it("moves a box between its places; a new one stands at its own, and one that left is gone", () => {
    expect(xs(between(at({ a: 0, gone: 5 }), at({ a: 100, b: 40 }), 0.5))).toEqual({ a: 50, b: 40 });
  });

  it("glides boxes to new places and brings a new one in near the end, then draws the places given", () => {
    const { frame } = withMotion();
    const { result, rerender } = renderHook(({ to }) => useGlide(to, "folders"), {
      initialProps: { to: at({ a: 0 }) },
    });
    expect(xs(result.current.spots)).toEqual({ a: 0 }); // the first drawing does not move
    const to = at({ a: 100, b: 40 });
    rerender({ to });
    expect(xs(result.current.spots)).toEqual({ a: 0, b: 40 });
    expect([result.current.opacity("a"), result.current.opacity("b"), result.current.opacity("a", "b")]).toEqual([
      1, 0, 0,
    ]);
    frame(175);
    expect(xs(result.current.spots)).toEqual({ a: 50, b: 40 });
    frame(175);
    expect(result.current.spots).toBe(to);
    expect(result.current.opacity("b")).toBe(1);
  });

  it("goes on from where a box is when it is sent elsewhere in mid-move", () => {
    const { frame } = withMotion();
    const { result, rerender } = renderHook(({ x }) => useGlide(at({ a: x }), "folders"), { initialProps: { x: 0 } });
    rerender({ x: 100 });
    frame(175);
    rerender({ x: 0 });
    expect(xs(result.current.spots)).toEqual({ a: 50 });
    frame(175);
    expect(xs(result.current.spots)).toEqual({ a: 25 });
  });

  it("draws another picture, a very large one, or any without motion, at its places at once", () => {
    withMotion();
    const { result, rerender } = renderHook(({ to, scope }) => useGlide(to, scope), {
      initialProps: { to: at({ a: 0 }), scope: "folders" },
    });
    rerender({ to: at({ a: 100 }), scope: "files" });
    expect(xs(result.current.spots)).toEqual({ a: 100 });
    const many = (x: number) => at(Object.fromEntries(Array.from({ length: MAX_GLIDING + 1 }, (_, i) => [`n${i}`, x])));
    rerender({ to: many(0), scope: "files" });
    rerender({ to: many(100), scope: "files" });
    expect(result.current.spots.get("n0")?.x).toBe(100);
    rerender({ to: at({ a: 0 }), scope: "files" });
    document.documentElement.style.setProperty("--duration-graph", "0ms");
    rerender({ to: at({ a: 100 }), scope: "files" });
    expect(xs(result.current.spots)).toEqual({ a: 100 });
  });

  it("glides a number, at once in another view or a drawing too large for it", () => {
    const { frame } = withMotion();
    const { result, rerender } = renderHook(({ to, scope, still }) => useGlideNumber(to, scope, still), {
      initialProps: { to: 1, scope: "a", still: false },
    });
    rerender({ to: 2, scope: "a", still: false });
    expect(result.current).toBe(1);
    frame(75);
    expect(result.current).toBe(1.5);
    frame(75);
    expect(result.current).toBe(2);
    rerender({ to: 1, scope: "b", still: false });
    expect(result.current).toBe(1);
    rerender({ to: 2, scope: "b", still: true });
    expect(result.current).toBe(2);
  });
});
