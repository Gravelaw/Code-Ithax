import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

const read = (path: string) => readFileSync(join(import.meta.dirname, path), "utf-8");
const imports = (text: string) => [...text.matchAll(/^import .*?"([^"]+)";$/gm)].map((m) => m[1]);

it("lists every screen's stylesheet once, the shared frame first", () => {
  const listed = imports(read("styles.ts"));
  const sheets = readdirSync(import.meta.dirname, { recursive: true, encoding: "utf-8" })
    .filter((f) => f.endsWith(".css"))
    .map((f) => `./${f.replaceAll("\\", "/")}`);
  expect([...listed].sort()).toEqual(sheets.sort());
  expect(listed[0]).toBe("./frame.css");
});

it("is the only file that brings in a stylesheet", () => {
  const views = readdirSync(import.meta.dirname, { recursive: true, encoding: "utf-8" });
  const others = views.filter((f) => /\.tsx?$/.test(f) && f !== "styles.ts" && !f.includes(".test."));
  expect(others.filter((f) => imports(read(f)).some((i) => i?.endsWith(".css")))).toEqual([]);
});

it.each(["app/src/main.tsx", "vscode/src/webview/main.tsx", "jupyterlab/src/page/main.tsx"])(
  "is imported by %s before anything that brings a screen",
  (entry) => {
    const all = imports(read(join("../../..", entry)));
    const at = all.indexOf("@codeithax/ui-core/views/styles.ts");
    expect(at).toBeGreaterThan(-1);
    expect(all.slice(0, at).every((i) => i?.endsWith(".css"))).toBe(true);
  },
);

it("gives no kind of button a rule of its own that is meant for something else", () => {
  const packages = join(import.meta.dirname, "../../..");
  const files = ["ui-core/src", "app/src", "vscode/src", "jupyterlab/src"].flatMap((dir) =>
    readdirSync(join(packages, dir), { recursive: true, encoding: "utf-8" }).map((f) => join(packages, dir, f)),
  );
  const text = (end: string) => files.filter((f) => f.endsWith(end)).map((f) => readFileSync(f, "utf-8"));
  const kinds = new Set(
    text(".tsx").flatMap((t) =>
      [...t.matchAll(/"cx-button ([^"]+)"/g)].flatMap((m) => m[1]?.split(" ").filter(Boolean) ?? []),
    ),
  );
  expect(kinds).toContain("cx-ghost");
  const taken = text(".css").flatMap((t) =>
    [
      ...t
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .matchAll(/([^{}]+)\{[^{}]*(?:position:\s*(?:fixed|absolute)|pointer-events:\s*none)/g),
    ].flatMap((m) => (m[1] ?? "").split(",").map((s) => s.trim())),
  );
  // `.cx-ghost` once named both a quiet button and the picture a drawing leaves, which took the buttons off their
  // place and let no click through.
  expect([...kinds].filter((k) => taken.includes(`.${k}`))).toEqual([]);
});
