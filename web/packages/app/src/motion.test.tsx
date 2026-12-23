import { glidePanes, motionMs } from "@codeithax/ui-core/motion.ts";
import { applyMotion, useMotion } from "@codeithax/ui-core/theme.ts";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const root = document.documentElement;
type Glide = { el: Element; from: string; ms: number; cancelled: boolean };
let glides: Glide[];

beforeEach(() => {
  glides = [];
  root.style.setProperty("--duration-move", "240ms");
  Element.prototype.animate = function (this: Element, frames: Keyframe[], opts: KeyframeAnimationOptions) {
    const glide: Glide = {
      el: this,
      from: String(frames[0]?.transform ?? frames[0]?.clipPath),
      ms: Number(opts.duration),
      cancelled: false,
    };
    glides.push(glide);
    return {
      cancel: () => {
        glide.cancelled = true;
      },
    } as Animation;
  } as unknown as typeof Element.prototype.animate;
});
afterEach(() => {
  document.body.innerHTML = "";
  root.removeAttribute("style");
  delete root.dataset.motion;
  delete root.dataset.input;
  vi.restoreAllMocks();
  Reflect.deleteProperty(Element.prototype, "animate");
});

/** Panes at these left edges and widths, as a layout engine would place them. */
function place(sizes: Record<string, [left: number, width: number]>) {
  for (const [cls, [left, width]] of Object.entries(sizes)) {
    const el = document.querySelector(`.${cls}`) ?? document.body.appendChild(document.createElement("div"));
    el.className = cls;
    el.getBoundingClientRect = () => ({ left, width, top: 0, right: left + width }) as DOMRect;
  }
}
const moved = () => glides.map((g) => [g.el.className, g.from, g.ms]);

describe("motion", () => {
  it("reads a duration token in either unit a build writes, and 0 without styles", () => {
    expect(motionMs("duration-move")).toBe(240);
    root.style.setProperty("--duration-move", ".24s");
    expect(motionMs("duration-move")).toBe(240);
    expect(motionMs("duration-graph")).toBe(0);
  });

  it("slides the panes to their new places when one folds, each from where it was", () => {
    place({ "cx-nav": [0, 240], "cx-side": [240, 240], "cx-main": [480, 600], "cx-inspector": [1080, 360] });
    glidePanes(() =>
      place({ "cx-nav": [0, 0], "cx-side": [0, 240], "cx-main": [240, 840], "cx-inspector": [1080, 360] }),
    );
    expect(moved()).toEqual([
      ["cx-side", "translate(240px, 0px)", 240],
      ["cx-main", "translate(240px, 0px)", 240],
    ]);
  });

  it("brings a pane that was folded away in from the window's edge", () => {
    place({ "cx-nav": [0, 0], "cx-main": [0, 840] });
    glidePanes(() => place({ "cx-nav": [0, 240], "cx-main": [240, 600] }));
    expect(moved()).toEqual([
      ["cx-nav", "translate(-240px, 0px)", 240],
      ["cx-main", "translate(-240px, 0px)", 240],
    ]);
  });

  it("uncovers the room a folding inspector leaves as its strip slides over it", () => {
    place({ "cx-main": [480, 600], "cx-inspector": [1080, 360] });
    glidePanes(() => place({ "cx-main": [480, 916], "cx-inspector": [1396, 44] }));
    expect(moved()).toEqual([
      ["cx-main", "inset(0 316px 0 0)", 240],
      ["cx-inspector", "translate(-316px, 0px)", 240],
    ]);
  });

  it("starts a second fold from where the panes are on the screen, in place of the first slide", () => {
    const inspector = document.body.appendChild(document.createElement("div"));
    inspector.className = "cx-inspector";
    let [left, width] = [1080, 360];
    // As in a browser, the box includes what is left of a running slide: here 172 of 316 px.
    const offset = () => (glides.some((g) => !g.cancelled) ? -172 : 0);
    inspector.getBoundingClientRect = () =>
      ({ left: left + offset(), width, right: left + offset() + width }) as DOMRect;
    glidePanes(() => {
      [left, width] = [1396, 44];
    });
    glidePanes(() => {
      [left, width] = [1080, 360];
    });
    expect(glides.map((g) => [g.from, g.cancelled])).toEqual([
      ["translate(-316px, 0px)", true],
      ["translate(144px, 0px)", false], // from 1224 to 1080
    ]);
  });

  it("only makes the change when motion is off", () => {
    root.style.setProperty("--duration-move", "0ms");
    place({ "cx-main": [240, 600] });
    const change = vi.fn(() => place({ "cx-main": [0, 840] }));
    glidePanes(change);
    expect(change).toHaveBeenCalledTimes(1);
    expect(glides).toEqual([]);
  });

  it("ends a slide under way when the next fold is made without motion", () => {
    place({ "cx-main": [240, 600] });
    glidePanes(() => place({ "cx-main": [0, 840] }));
    expect(glides.map((g) => g.cancelled)).toEqual([false]);
    root.style.setProperty("--duration-move", "0ms");
    glidePanes(() => place({ "cx-main": [240, 600] }));
    expect(glides.map((g) => g.cancelled)).toEqual([true]);
  });

  it("marks the page while the person works by keys, until the pointer is used", () => {
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Control" }));
    expect(root.dataset.input).toBeUndefined(); // half of a Ctrl and click
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "k" }));
    expect(root.dataset.input).toBe("keys");
    window.dispatchEvent(new Event("pointermove"));
    expect(root.dataset.input).toBeUndefined();
  });

  it("marks the page for Reduce motion, and takes the mark off again", () => {
    applyMotion(true);
    expect(root.dataset.motion).toBe("off");
    applyMotion(false);
    expect(root.dataset.motion).toBeUndefined();
  });

  it("puts a saved Reduce motion back on the page on load", async () => {
    localStorage.setItem("codeithax.motion", JSON.stringify({ state: { reduced: true }, version: 0 }));
    await useMotion.persist.rehydrate();
    expect(useMotion.getState().reduced).toBe(true);
    expect(root.dataset.motion).toBe("off");
    useMotion.getState().setReduced(false);
    localStorage.clear();
  });
});
