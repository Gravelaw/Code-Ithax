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
    // Motion: durations and easings are tokens, and what moves is named (never `all`).
    [
      /\b(?:transition|animation)[\w-]*:\s*([^;]*)/,
      (m) => /(?<![\w-])(?:[\d.]+m?s|ease|linear|all)\b|cubic-/.test(m[1] ?? ""),
    ],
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
      ".i { transition: opacity 200ms; }",
      ".j { transition: all var(--duration-fast); }",
      ".k { transition: opacity var(--duration-fast) ease-in; }",
      ".l { animation: cx-fade var(--duration-fast) var(--ease-enter); }",
    ].join("\n");
    expect(rawValues(css)).toEqual([
      "x.css:1  .a { color: #fff; }",
      "x.css:2  .b { font-weight: 600; }",
      "x.css:3  .c { padding: 0 10px; }",
      "x.css:8  .h { border-radius: 3px; }",
      "x.css:10  .i { transition: opacity 200ms; }",
      "x.css:11  .j { transition: all var(--duration-fast); }",
      "x.css:12  .k { transition: opacity var(--duration-fast) ease-in; }",
    ]);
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
