import { describe, expect, it } from "vitest";
import { hiddenSides, moreText } from "./ScrollCanvas.tsx";

describe("a drawing wider than its pane", () => {
  it("says which sides go on, from the box's sizes and scroll position", () => {
    expect(hiddenSides({ scrollLeft: 0, clientWidth: 600, scrollWidth: 600 })).toEqual({ left: false, right: false });
    expect(hiddenSides({ scrollLeft: 0, clientWidth: 600, scrollWidth: 4096 })).toEqual({ left: false, right: true });
    expect(hiddenSides({ scrollLeft: 300, clientWidth: 600, scrollWidth: 4096 })).toEqual({ left: true, right: true });
    // Only the drawing's own empty edge is out of sight.
    for (const margin of [6, 16, 24, 48]) {
      expect(hiddenSides({ scrollLeft: 0, clientWidth: 600, scrollWidth: 600 + margin }, margin).right).toBe(false);
      expect(hiddenSides({ scrollLeft: 0, clientWidth: 600, scrollWidth: 601 + margin }, margin).right).toBe(true);
    }
    // Scrolled to the end, give or take a rounded pixel.
    expect(hiddenSides({ scrollLeft: 3495.5, clientWidth: 600, scrollWidth: 4096 })).toEqual({
      left: true,
      right: false,
    });
  });

  it("says so above it only while some of it is out of sight", () => {
    expect(moreText({ left: false, right: false })).toBeUndefined();
    expect(moreText({ left: false, right: true })).toMatch(/wider than this pane: scroll sideways/);
    expect(moreText({ left: false, right: true })).toMatch(/Show as table/);
    expect(moreText({ left: true, right: true })).toMatch(/wider than this pane/);
    expect(moreText({ left: true, right: false })).toMatch(/scroll back to the left/);
  });
});
