import { describe, expect, it } from "vitest";
import { isHidden } from "./hidden.ts";
import { fitZoom, MAX_ZOOM, MIN_ZOOM, stepZoom } from "./zoom.ts";

describe("overview zoom", () => {
  it("steps in and out from any zoom and stops at the ends", () => {
    expect(stepZoom(1, 1)).toBe(1.25);
    expect(stepZoom(1, -1)).toBe(0.8);
    expect(stepZoom(0.9, 1)).toBe(1); // a fitted zoom between steps goes to the next one
    expect(stepZoom(0.9, -1)).toBe(0.8);
    expect(stepZoom(MAX_ZOOM, 1)).toBe(MAX_ZOOM);
    expect(stepZoom(MIN_ZOOM, -1)).toBe(MIN_ZOOM);
  });

  it("fits a large drawing into its box, never enlarges a small one, and never goes below the last step", () => {
    expect(fitZoom(2000, 500, 1000, 1000)).toBe(0.5);
    expect(fitZoom(500, 2000, 1000, 1000)).toBe(0.5);
    expect(fitZoom(100, 100, 1000, 1000)).toBe(1);
    expect(fitZoom(100000, 100, 1000, 1000)).toBe(MIN_ZOOM);
    expect(fitZoom(0, 0, 1000, 1000)).toBe(1);
  });
});

describe("hidden boxes", () => {
  it("hides a path and everything under it, but not a sibling that starts with the same letters", () => {
    expect(isHidden("tests", ["tests"])).toBe(true);
    expect(isHidden("tests/unit/a.py", ["tests"])).toBe(true);
    expect(isHidden("tests_extra", ["tests"])).toBe(false);
    expect(isHidden("src/a.py", ["tests"])).toBe(false);
  });

  it("hides the root files with the root box, but at the Folders level only the box itself", () => {
    expect(isHidden(".", ["."], "folder")).toBe(true);
    expect(isHidden("src", ["."], "folder")).toBe(false); // a top-level folder, not a root file
    expect(isHidden("setup.py", ["."], "file")).toBe(true);
    expect(isHidden("src/a.py", ["."], "file")).toBe(false);
  });

  it("hides a cluster only by its own id", () => {
    expect(isHidden("cluster:c1", ["cluster:c1"], "cluster")).toBe(true);
    expect(isHidden("cluster:c1/x", ["cluster:c1"])).toBe(false);
  });
});
