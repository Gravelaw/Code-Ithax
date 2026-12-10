import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { type Tokens, toCss, toTs } from "./generate.ts";

const tokens = JSON.parse(
  readFileSync(join(import.meta.dirname, "../../../../../design/system/tokens.json"), "utf-8"),
) as Tokens;

describe("tokens", () => {
  const css = toCss(tokens);

  it("writes every colour for both themes", () => {
    for (const t of tokens.color.tokens) {
      expect(css).toContain(`--${t.name}: ${t.value.paper};`);
      expect(css).toContain(`--${t.name}: ${t.value.ink};`);
    }
  });

  it("follows the OS unless a theme is picked", () => {
    expect(css).toContain('[data-theme="ink"] {');
    expect(css).toContain(':root:not([data-theme="paper"])');
  });

  it("exposes type, layout and focus tokens", () => {
    expect(css).toContain("--type-body-size: 13px;");
    expect(css).toContain("--type-floor: 12px;");
    expect(css).toContain("--focus-ring-width: 2px;");
    expect(css).toContain("--font-mono:");
  });

  it("keeps the edge table typed", () => {
    expect(toTs(tokens)).toContain('"edge-calls"');
  });
});
