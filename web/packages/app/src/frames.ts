// Test help for what moves: frames drawn when a test says so, and the slides the page asked the browser for.
import { act } from "@testing-library/react";
import { onTestFinished, vi } from "vitest";

export type Slide = { el: Element; frames: Keyframe[]; ms: number; done: () => void };

/** Gives the page the design system's durations, which jsdom has no styles for, until the test ends. */
export function withMotion(): { slides: Slide[]; frame: (msLater: number) => void } {
  const root = document.documentElement;
  for (const [token, ms] of Object.entries({ fast: 100, base: 150, move: 240, graph: 350 }))
    root.style.setProperty(`--duration-${token}`, `${ms}ms`);
  let now = 1000;
  let next = 1;
  const asked = new Map<number, FrameRequestCallback>();
  vi.spyOn(performance, "now").mockImplementation(() => now);
  vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => {
    asked.set(next, f);
    return next++;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => asked.delete(id));
  const slides: Slide[] = [];
  Element.prototype.animate = function (this: Element, frames: Keyframe[], opts: KeyframeAnimationOptions) {
    const animation = { cancel: () => {}, onfinish: null as (() => void) | null };
    slides.push({ el: this, frames, ms: Number(opts.duration), done: () => animation.onfinish?.() });
    return animation;
  } as unknown as typeof Element.prototype.animate;
  onTestFinished(() => {
    root.removeAttribute("style");
    Reflect.deleteProperty(Element.prototype, "animate");
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
  return {
    slides,
    frame: (msLater) =>
      act(() => {
        now += msLater;
        const due = [...asked.values()];
        asked.clear();
        for (const f of due) f(now);
      }),
  };
}
