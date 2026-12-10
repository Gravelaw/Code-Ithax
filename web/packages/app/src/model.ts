// Shapes of the REST responses the Explorer reads (src/codeithax/store/repo.py: SymbolRow, EdgeRow,
// FileRow). The OpenAPI schema types them as plain objects, so these are asserted at the boundary.

export type CodeSymbol = {
  id: string;
  kind: string;
  name: string;
  qualname: string;
  path: string;
  lang: string;
  start_line: number;
  end_line: number;
  signature: string | null;
  docstring: string | null;
  parent_id: string | null;
  is_test: boolean;
};

export type Edge = {
  other_id: string;
  other_name: string;
  other_path: string;
  kind: string;
  confidence: "low" | "medium" | "high";
  resolver: string;
  line: number | null;
  args: string | null;
};

export type SymbolDetail = CodeSymbol & { children: CodeSymbol[]; callers: Edge[]; callees: Edge[] };
export type OutlineItem = CodeSymbol & { children: CodeSymbol[] };
export type FileStatus = "fresh" | "stale" | "failed" | "skipped";
export type FileItem = {
  path: string;
  lang: string;
  status: FileStatus;
  parse_errors: number;
  error: string | null;
  indexed_at: string;
};
export type Workspace = { id: string; name: string; root: string };

/** Search facets (NAV-01). Values are the API's `kind` names. */
export const SEARCH_KINDS = ["function", "method", "class", "constant", "variable", "module"] as const;

/** Kind tags shown before a name (design/system/README.md, "The code graph"). */
export const KIND_TAG: Record<string, string> = {
  function: "fn",
  method: "fn",
  class: "class",
  struct: "class",
  constant: "const",
  variable: "var",
  attribute: "attr",
  test: "test",
  module: "mod",
  import: "imp",
  block: "blk",
  cell: "cell",
};

/** Confidence marker from the edge table: none for high, ~ for medium, ? for low. */
export const CONFIDENCE_MARK: Record<Edge["confidence"], string> = { high: "", medium: "~", low: "?" };

/** Relation groups for the inspector, in reading order: who uses this, then what it uses. */
export const RELATIONS: { dir: "in" | "out"; kinds: string[]; label: string }[] = [
  { dir: "in", kinds: ["calls"], label: "Called by" },
  { dir: "in", kinds: ["references", "reads", "writes"], label: "Referenced by" },
  { dir: "in", kinds: ["tests", "covers"], label: "Tests" },
  { dir: "in", kinds: ["inherits", "overrides"], label: "Subclasses and overrides" },
  { dir: "in", kinds: ["imports"], label: "Imported by" },
  { dir: "out", kinds: ["calls"], label: "Calls" },
  { dir: "out", kinds: ["reads", "writes", "references"], label: "Reads and writes" },
  { dir: "out", kinds: ["inherits", "overrides"], label: "Inherits from" },
  { dir: "out", kinds: ["imports"], label: "Imports" },
];
