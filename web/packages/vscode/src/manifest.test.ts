import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// What `vsce package` and the Marketplace need from package.json (ADR-60 addendum 6).
const here = (path: string) => new URL(path, import.meta.url);
const manifest = JSON.parse(readFileSync(here("../package.json"), "utf8")) as {
  name: string;
  publisher: string;
  main: string;
  license: string;
  files: string[];
  repository: { url: string };
  scripts: Record<string, string>;
  devDependencies: Record<string, string>;
};

describe("the extension manifest", () => {
  it("has a name and publisher vsce accepts, so the extension ID is codeithax.codeithax", () => {
    // vsce refuses a scoped npm name such as @codeithax/vscode.
    const vsceName = /^[a-z0-9][a-z0-9-]*$/i;
    expect(manifest.name).toMatch(vsceName);
    expect(manifest.publisher).toMatch(vsceName);
    expect(`${manifest.publisher}.${manifest.name}`).toBe("codeithax.codeithax");
  });

  it("packages the bundle, the licence and the README, and nothing else", () => {
    expect(manifest.files).toEqual(["dist", "LICENSE", "README.md"]);
    expect(manifest.main.startsWith("./dist/")).toBe(true);
    expect(existsSync(here("../README.md"))).toBe(true);
  });

  it("ships the repository's own licence", () => {
    expect(manifest.license).toBe("MIT");
    expect(readFileSync(here("../LICENSE"), "utf8")).toBe(readFileSync(here("../../../../LICENSE"), "utf8"));
  });

  it("names the repository, which vsce warns about when it is missing", () => {
    expect(manifest.repository.url).toBe("https://github.com/Gravelaw/Code-Ithax.git");
  });

  it("packages with a pinned vsce into one fixed file, the bundle's dependencies left out", () => {
    expect(manifest.devDependencies["@vscode/vsce"]).toMatch(/^\d+\.\d+\.\d+$/);
    expect(manifest.scripts.package).toBe("vsce package --no-dependencies -o codeithax.vsix");
  });
});
