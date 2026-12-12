import type { components } from "@codeithax/api-client";
import { plural, testsSummary } from "./lenses.ts";

type Definition = components["schemas"]["DefinitionOut"];
type SymbolDetail = components["schemas"]["SymbolDetailOut"];
type LinkedTest = components["schemas"]["LinkedTestOut"];

const code = (s: string) => `\`${s.replace(/`/g, "'")}\``;

/**
 * The Markdown of a hover over a name: what Code-Ithax resolved it to, how sure it is, and the
 * symbol's callers, callees and tests. Signatures and docs are left to the language's own hover.
 * Null when the name is not a reference to, or the definition of, an indexed symbol.
 */
export function hoverMarkdown(
  def: Definition,
  detail: SymbolDetail | null,
  tests: readonly LinkedTest[],
): string | null {
  if (def.symbol === null || detail === null || (def.match !== "reference" && def.match !== "definition")) return null;
  const s = def.symbol;
  const lines = [`**Code-Ithax** ${s.kind} ${code(s.qualname)}`];
  if (def.match === "reference" && def.confidence) {
    lines.push(`Resolved ${def.how ? `by ${def.how}, ` : ""}${def.confidence} confidence.`);
  }
  const calls = s.kind === "class" || s.kind === "struct" ? "" : `, ${plural(detail.callees.length, "callee")}`;
  lines.push(`${plural(detail.callers.length, "caller")}${calls}, ${testsSummary(tests)}.`);
  return lines.join("\n\n");
}
