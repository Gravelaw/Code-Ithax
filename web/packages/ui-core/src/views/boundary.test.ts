import { readdirSync, readFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, expect, it } from "vitest";

// ui-core holds the views every host mounts (ADR-09; build plan, Phase 0). A host (the browser app, later
// the VS Code and JupyterLab panels) imports ui-core, never the other way: a view that reached into the
// browser app's shell or router would not mount anywhere else.
const SRC = resolve(import.meta.dirname, "..");

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? sources(join(dir, e.name)) : /\.(ts|tsx)$/.test(e.name) ? [join(dir, e.name)] : [],
  );
}

describe("ui-core boundary", () => {
  it("imports nothing from a host and no file outside its own src", () => {
    const bad: string[] = [];
    for (const file of sources(SRC)) {
      for (const m of readFileSync(file, "utf-8").matchAll(/(?:from|import)\s*\(?\s*"([^"]+)"/g)) {
        const spec = m[1] ?? "";
        const outside = spec.startsWith(".") && relative(SRC, resolve(file, "..", spec)).startsWith("..");
        if (spec.startsWith("@codeithax/app") || outside) bad.push(`${relative(SRC, file)}: ${spec}`);
      }
    }
    expect(bad).toEqual([]);
  });

  it("holds the views the browser app routes to", () => {
    const views = readdirSync(join(SRC, "views"));
    for (const screen of ["Explorer.tsx", "Overview.tsx", "Tests.tsx", "Stats.tsx", "Errors.tsx", "Notes.tsx"]) {
      expect(views).toContain(screen);
    }
  });
});
