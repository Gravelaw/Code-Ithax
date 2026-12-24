import { useHello } from "../../api.tsx";
import type { Edge } from "../../model.ts";

type Confidence = Edge["confidence"];

/** Confidence marker beside a name in a list: none for high, ~ for medium, ? for low. A graph shows it by
 * the colour, weight and head of its arrows (focus/edges.tsx). */
export const CONFIDENCE_MARK: Record<Confidence, string> = { high: "", medium: "~", low: "?" };

/** Resolver names as people read them (architecture.md, "Edges"). Unknown names show as sent. */
export const RESOLVER_WORDS: Record<string, string> = {
  naming: "name match",
  treesitter: "read from the code",
  static: "followed from the test",
  jedi: "Jedi",
  scip: "SCIP",
  lsp: "language server",
  coverage: "coverage",
  runtime: "seen running",
  route: "web address",
  llm: "suggestion",
};

/** What found an edge, for a reader who does not know the tool's name. */
export const FOUND_BY: Record<string, string> = {
  naming: "comparing names across the project",
  treesitter: "reading the code, without running it",
  static: "following the calls and uses the test makes",
  jedi: "Jedi, a tool that works out what each Python name refers to",
  scip: "a SCIP index, which the language's own compiler tools write",
  lsp: "the language server, the tool editors use for Go to definition",
  coverage: "a test run that recorded which lines it ran",
  runtime: "a test run or a stack trace that shows this very call",
  route: "matching the web address the code asks for to a route of the server",
  llm: "a language model: check it before relying on it",
};

const MEANS: Record<Confidence, string> = {
  high: "High confidence: a closer check, a test run or a stack trace confirmed it.",
  medium:
    "Medium confidence: following the name through this file and its imports leads here, but nothing confirmed it.",
  low: "Low confidence: only the name matches, so it may be another one with the same name.",
};

/** What "disputed" means, in the words every view uses. */
export const DISPUTED = "Disputed: a closer check of this call could not confirm its target.";

/** What a confidence level means for this edge: high edges from the parse tree are its structure
 * (a module or class containing what it defines), not a confirmed guess. */
export function means(confidence: Confidence, resolver: string): string {
  if (confidence === "high" && resolver === "treesitter") return "High confidence: the code says so directly.";
  if (resolver === "route")
    return "Medium confidence: the web address this call asks for fits this route, but nothing confirmed it.";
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
      title={`${means(confidence, resolver)} Found by ${FOUND_BY[resolver] ?? by}.${disputed ? ` ${DISPUTED}` : ""}`}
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
  if (!items.some((e) => e.confidence !== "high")) return null;
  return (
    <p className="cx-faint cx-legend">
      ~ medium: the name leads here through this file and its imports. ? low: only the name matches.
      {items.some((e) => e.disputed) && " Dashed or marked disputed: a closer check of the call could not confirm it."}
      <ConfirmHint />
    </p>
  );
}

/** How to firm up guessed calls, where the server can check them. */
export function ConfirmHint() {
  const hello = useHello();
  if (!hello.data?.capabilities?.includes("index.precise")) return null;
  return <> To confirm Python calls, run the Jedi check on Index status.</>;
}
