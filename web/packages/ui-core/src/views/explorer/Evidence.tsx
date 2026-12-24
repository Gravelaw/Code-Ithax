import { useHello } from "../../api.tsx";
import type { Edge } from "../../model.ts";

type Confidence = Edge["confidence"];

/** Confidence marker beside a name in a list: none for high, ~ for medium, ? for low. A graph shows it by
 * the colour, weight and head of its arrows (focus/edges.tsx). */
export const CONFIDENCE_MARK: Record<Confidence, string> = { high: "", medium: "~", low: "?" };

/** How sure a link is, in words, for a link that is not sure; a sure one says nothing (owner, 2026-12-24). */
export function unsure({ confidence, disputed }: { confidence?: string | null; disputed?: boolean }): string {
  const words = confidence === "high" ? "" : confidence === "medium" ? "likely" : "a guess";
  return [words, disputed ? "not confirmed" : ""].filter(Boolean).join(" · ");
}

/** What found an edge, for a reader who does not know the tool's name. */
export const FOUND_BY: Record<string, string> = {
  naming: "comparing names across the project",
  treesitter: "reading the code, without running it",
  static: "following the calls and uses the test makes",
  jedi: "a closer check of what each Python name refers to",
  scip: "an index that the language's own compiler tools write",
  lsp: "the language server, the tool editors use for Go to definition",
  coverage: "a test run that recorded which lines it ran",
  runtime: "a test run or a stack trace that shows this very call",
  route: "matching the web address the code asks for to a route of the server",
  llm: "a language model: check it before relying on it",
};

const MEANS: Record<Confidence, string> = {
  high: "Sure: a closer check, a test run or a stack trace confirmed it.",
  medium: "Likely: following the name through this file and its imports leads here, but nothing confirmed it.",
  low: "A guess: only the name matches, so it may be another one with the same name.",
};

/** What "not confirmed" (a disputed call) means, in the words every view uses. */
export const DISPUTED = "Not confirmed: a closer check of this call could not confirm its target.";

/** What a confidence level means for this edge: high edges from the parse tree are its structure
 * (a module or class containing what it defines), not a confirmed guess. */
export function means(confidence: Confidence, resolver: string): string {
  if (confidence === "high" && resolver === "treesitter") return "Sure: the code says so directly.";
  if (resolver === "route")
    return "Likely: the web address this call asks for fits this route, but nothing confirmed it.";
  return MEANS[confidence];
}

/** How sure the index is about one edge, on the edges that are not sure; its tooltip says what found it
 * (ADR-04). `kind` names the edge where its list does not; `sure` is said for a sure edge in a table. */
export function Evidence({
  confidence,
  resolver,
  kind,
  sure,
  disputed = false,
}: {
  confidence: Confidence;
  resolver: string;
  kind?: string;
  sure?: string;
  disputed?: boolean;
}) {
  const mark = CONFIDENCE_MARK[confidence];
  const words = [kind, unsure({ confidence, disputed }) || sure].filter(Boolean).join(" · ");
  if (!words) return null;
  return (
    <span
      className="cx-faint cx-evidence"
      title={`${means(confidence, resolver)} Found by ${FOUND_BY[resolver] ?? resolver}.${disputed ? ` ${DISPUTED}` : ""}`}
    >
      {mark && (
        <span className="cx-conf-mark" aria-hidden="true">
          {mark}
        </span>
      )}
      {words}
    </span>
  );
}

/** One line under a list that holds guesses: what the marks mean and how to firm them up. */
export function ConfidenceLegend({ items }: { items: { confidence: Confidence; disputed?: boolean }[] }) {
  if (!items.some((e) => e.confidence !== "high")) return null;
  return (
    <p className="cx-faint cx-legend">
      ~ likely: the name leads here through this file and its imports. ? a guess: only the name matches.
      {items.some((e) => e.disputed) &&
        " Dashed or marked not confirmed: a closer check of the call could not confirm it."}
      <ConfirmHint />
    </p>
  );
}

/** How to firm up guessed calls, where the server can check them. */
export function ConfirmHint() {
  const hello = useHello();
  if (!hello.data?.capabilities?.includes("index.precise")) return null;
  return <> To confirm Python calls, run the check on Index status.</>;
}
