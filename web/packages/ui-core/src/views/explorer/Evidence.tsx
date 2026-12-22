import { useHello } from "../../api.tsx";
import type { Edge } from "../../model.ts";

type Confidence = Edge["confidence"];

/** Confidence marker from the edge table: none for high, ~ for medium, ? for low. */
export const CONFIDENCE_MARK: Record<Confidence, string> = { high: "", medium: "~", low: "?" };

/** Resolver names as people read them (architecture.md, "Edges"). Unknown names show as sent. */
export const RESOLVER_WORDS: Record<string, string> = {
  naming: "name match",
  treesitter: "parse tree",
  jedi: "Jedi",
  scip: "SCIP",
  lsp: "language server",
  coverage: "coverage",
  runtime: "stack trace",
  llm: "suggestion",
};

const MEANS: Record<Confidence, string> = {
  high: "High confidence: a precise tool or a test run confirmed the target.",
  medium: "Medium confidence: bound through scopes, self. and imports in the parse tree.",
  low: "Low confidence: matched by name only.",
};

/** What "disputed" means, in the words every view uses. */
export const DISPUTED = "Disputed: a closer check of this call could not confirm its target.";

/** What a confidence level means for this edge: high edges from the parse tree are its structure
 * (a module or class containing what it defines), not a confirmed guess. */
export function means(confidence: Confidence, resolver: string): string {
  if (confidence === "high" && resolver === "treesitter")
    return "High confidence: read from the structure of the parse tree.";
  return MEANS[confidence];
}

/** How sure the index is about one edge, and which resolver found it (ADR-04). */
export function Evidence({
  confidence,
  resolver,
  kind,
  disputed = false,
}: {
  confidence: Confidence;
  resolver: string;
  kind?: string;
  disputed?: boolean;
}) {
  const mark = CONFIDENCE_MARK[confidence];
  const by = RESOLVER_WORDS[resolver] ?? resolver;
  return (
    <span
      className="cx-faint cx-evidence"
      title={`${means(confidence, resolver)} Found by: ${by}.${disputed ? ` ${DISPUTED}` : ""}`}
    >
      {mark && (
        <span className="cx-conf-mark" aria-hidden="true">
          {mark}
        </span>
      )}
      {kind && `${kind} · `}
      {confidence} · {by}
      {disputed && " · disputed"}
    </span>
  );
}

/** One line under a list that holds guesses: what the marks mean and how to firm them up. */
export function ConfidenceLegend({ items }: { items: { confidence: Confidence; disputed?: boolean }[] }) {
  const hello = useHello();
  if (!items.some((e) => e.confidence !== "high")) return null;
  return (
    <p className="cx-faint cx-legend">
      ~ medium: bound in the same file, through self. or through imports. ? low: matched by name only.
      {items.some((e) => e.disputed) && " Dashed or marked disputed: a closer check of the call could not confirm it."}
      {hello.data?.capabilities?.includes("index.precise") && " The Jedi check on Index status confirms Python calls."}
    </p>
  );
}
