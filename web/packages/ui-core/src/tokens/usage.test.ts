// Every stylesheet takes its colours, type, radii and spacing from the design tokens
// (design/system/tokens.json), so screens stay consistent. A raw value that has to stay
// (an optical offset, a hairline) carries a `/* raw: why */` comment on its line.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const web = join(import.meta.dirname, "../../../..");
const roots = ["packages/app/src", "packages/ui-core/src", "packages/vscode/src"].map((r) => join(web, r));

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return walk(path);
    return /\.(css|tsx?)$/.test(name) ? [path] : [];
  });
}

const files = roots.flatMap(walk).map((path) => ({ path: relative(web, path), text: readFileSync(path, "utf-8") }));
const sheets = files.filter(
  (f) => f.path.endsWith(".css") && !f.path.includes("/generated/") && !f.path.endsWith("fonts.css"),
);

/** Lines of the stylesheets that break a rule, as "file:line  text". */
function rawValues(text: string, path = "x.css"): string[] {
  const out: string[] = [];
  const rules: [RegExp, (m: RegExpMatchArray) => boolean][] = [
    [/#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(/, () => true],
    [/\bfont-weight:\s*\d/, () => true],
    [/\bfont-size:\s*[\d.]+(?:px|rem)\b/, () => true],
    // 1px and 2px are hairlines (a tiny swatch's corners, row gaps); anything larger is a token.
    [/\bborder-radius:\s*([^;]*)/, (m) => /(?<![\w.])(?:[3-9]|\d{2,})px/.test(m[1] ?? "")],
    [
      /\b(?:margin|padding|gap|row-gap|column-gap)(?:-[a-z]+)?:\s*([^;]*)/,
      (m) => /(?<![\w.])-?(?:[3-9]|\d{2,})px/.test(m[1] ?? ""),
    ],
  ];
  text.split("\n").forEach((line, i) => {
    if (line.includes("/* raw:")) return;
    const code = line.replace(/\/\*.*?\*\//g, "");
    if (/^\s*--[\w-]+\s*:/.test(code)) return; // a local custom property is a named value
    for (const [re, bad] of rules) {
      const m = code.match(re);
      if (m && bad(m)) {
        out.push(`${path}:${i + 1}  ${line.trim()}`);
        return;
      }
    }
  });
  return out;
}

/** Transitions and animations with a duration or easing that is not a token, or that name no property (`all`).
 * Read as whole declarations, since a list of transitions takes a line each. */
function rawMotion(text: string, path = "x.css"): string[] {
  const code = text.replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, " "));
  return [...code.matchAll(/(?<![\w-])(?:transition|animation)[\w-]*\s*:\s*([^;}]*)/g)]
    .filter((m) => /(?<![\w-])(?:\.?\d[\d.]*m?s|ease|linear|steps?|all)\b|cubic-/.test(m[1] ?? ""))
    .map((m) => `${path}:${code.slice(0, m.index).split("\n").length}`);
}

describe("token usage", () => {
  it("finds raw values and lets marked ones through", () => {
    const css = [
      ".a { color: #fff; }",
      ".b { font-weight: 600; }",
      ".c { padding: 0 10px; }",
      ".d { gap: 2px var(--space-2); }",
      ".e { border-radius: 50%; }",
      ".f { margin-left: -3px; /* raw: overlaps the border */ }",
      ".g { font-size: 0.92em; }",
      ".h { border-radius: 3px; }",
      "  --tree-indent: 14px;",
    ].join("\n");
    expect(rawValues(css)).toEqual([
      "x.css:1  .a { color: #fff; }",
      "x.css:2  .b { font-weight: 600; }",
      "x.css:3  .c { padding: 0 10px; }",
      "x.css:8  .h { border-radius: 3px; }",
    ]);
  });

  it("finds raw durations and easings, also in a list over several lines", () => {
    const css = [
      ".a { transition: opacity 200ms; }",
      ".b { transition: all var(--duration-fast); }",
      ".c { transition: opacity var(--duration-fast) ease-in; }",
      ".d { animation: cx-fade var(--duration-fast) var(--ease-enter) var(--delay-wait) backwards; }",
      ".e { transition: /* 200ms */ opacity var(--duration-fast); }",
      ".f {",
      "  transition:",
      "    opacity var(--duration-fast) var(--ease-enter),",
      "    color .2s var(--ease-enter);",
      "}",
      ".g { transition: opacity var(--duration-fast) steps(4); }",
    ].join("\n");
    expect(rawMotion(css)).toEqual(["x.css:1", "x.css:2", "x.css:3", "x.css:7", "x.css:11"]);
  });

  it("uses tokens for every duration and easing in every stylesheet", () => {
    expect(sheets.flatMap((s) => rawMotion(s.text, s.path))).toEqual([]);
  });

  it("lets words that say something is loading wait before they show (ADR-98)", () => {
    const views = files.filter((f) => f.path.includes("/views/") && !f.path.includes(".test."));
    const said = views.flatMap((f) =>
      [...f.text.matchAll(/<\w+([^<>]*)>\s*(?:Loading|Reading the (?:summary|flaky))/g)].map((m) => [f.path, m[1]]),
    );
    expect(said.length).toBeGreaterThan(20);
    expect(said.filter(([, attributes]) => !attributes?.includes("cx-wait"))).toEqual([]);
  });

  it("uses tokens for colour, type, radii and spacing in every stylesheet", () => {
    expect(sheets.length).toBeGreaterThan(10);
    expect(sheets.flatMap((s) => rawValues(s.text, s.path))).toEqual([]);
  });

  it("refers only to custom properties that exist", () => {
    // Set at run time by react-aria's Tree on each row.
    const defined = new Set<string>(["--tree-item-level"]);
    // Test files are left out: their fixtures would define what they only mention.
    for (const f of files.filter((x) => !/\.test\.tsx?$/.test(x.path))) {
      for (const m of f.text.matchAll(/(--[a-zA-Z][\w-]*)\s*:/g)) defined.add(m[1] as string);
      for (const m of f.text.matchAll(/["'](--[a-zA-Z][\w-]*)["']/g)) defined.add(m[1] as string);
    }
    const tokens = readFileSync(join(web, "packages/ui-core/src/generated/tokens.css"), "utf-8");
    for (const m of tokens.matchAll(/(--[\w-]+)\s*:/g)) defined.add(m[1] as string);
    // var(--x, fallback) may name an optional property; a name ending in "-" is built in code.
    const missing = files.flatMap((f) =>
      [...f.text.matchAll(/var\((--[a-zA-Z][\w-]*[a-zA-Z0-9])\s*\)/g)]
        .map((m) => m[1] as string)
        .filter((name) => !defined.has(name))
        .map((name) => `${f.path}: ${name}`),
    );
    expect(missing).toEqual([]);
  });
});
