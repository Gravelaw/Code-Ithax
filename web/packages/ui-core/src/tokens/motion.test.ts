// Reduced motion and key presses turn motion off by setting the duration tokens to 0 (base.css), so every
// duration token must be named there: one left out would keep moving.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

const read = (path: string) => readFileSync(join(import.meta.dirname, path), "utf-8");
const tokens = JSON.parse(read("../../../../../design/system/tokens.json")) as {
  duration: { tokens: { name: string }[] };
};
const durations = tokens.duration.tokens.map((t) => t.name).filter((n) => n.startsWith("duration-"));
const base = read("../base.css");

/** The duration tokens a rule of base.css sets to 0. */
function zeroed(selector: string): string[] {
  const at = base.indexOf(selector);
  expect(at).toBeGreaterThan(-1);
  const body = base.slice(at, base.indexOf("}", at));
  return [...body.matchAll(/--(duration-[\w-]+): 0ms;/g)].map((m) => m[1] as string);
}

it.each([':root[data-motion="off"]', "vscode-reduce-motion", "@media (prefers-reduced-motion: reduce)"])(
  "sets every duration to 0 for %s",
  (selector) => {
    expect(durations.length).toBeGreaterThan(3);
    expect(zeroed(selector)).toEqual(durations);
  },
);

it("leaves only a graph's moves after a key press", () => {
  expect(zeroed(':root[data-input="keys"]')).toEqual(durations.filter((d) => d !== "duration-graph"));
});

/** The z-index a stylesheet gives this selector, in a rule of its own. */
function level(path: string, selector: string): number {
  const rules = read(path).split(`\n${selector} {\n`).slice(1);
  const set = rules.map((r) => /z-index: (\d+)/.exec(r.slice(0, r.indexOf("}")))?.[1]).filter(Boolean);
  expect(set).toHaveLength(1);
  return Number(set[0]);
}

it("keeps the command palette over the panes, which lie over each other while they slide", () => {
  const scrim = level("../../../app/src/shell/shell.css", ".cx-scrim");
  expect(scrim).toBeGreaterThan(level("../views/motion.css", ".cx-inspector"));
  expect(scrim).toBeGreaterThan(level("../views/frame.css", ".cx-pane-edge"));
});

it("keeps the tutorial card over the edges of the rail and Files, which it lies across", () => {
  const card = level("../../../app/src/shell/shell.css", ".cx-tutorial");
  expect(card).toBeGreaterThan(level("../views/frame.css", ".cx-side-edge,\n.cx-nav-edge"));
});

it("gives no room to the inspector's column on a screen without one", () => {
  for (const [path, grid] of [
    ["../../../app/src/shell/shell.css", ".cx-shell"],
    ["../panel/panel.css", ".cx-panel-body"],
  ] as const)
    expect(read(path)).toContain(`\n${grid}:has(.cx-main-wide) {\n  --inspector-width: 0px;\n}`);
});

it("brings a new faint line in to its faint strength, not to full strength first", () => {
  const css = read("../views/overview/overview.css");
  expect(css).toMatch(/\.cx-mod-edge \{[^}]*opacity: var\(--arrived, 1\);/);
  expect(css).toMatch(/\.cx-mod-edge-faint \{[^}]*opacity: calc\([\d.]+ \* var\(--arrived, 1\)\);/);
});
