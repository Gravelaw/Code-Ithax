// Response shapes the Explorer reads, from the generated OpenAPI types (src/codeithax/api/models.py).
import type { components } from "@codeithax/api-client";

type Schemas = components["schemas"];
export type CodeSymbol = Schemas["SymbolOut"];
export type Edge = Schemas["EdgeOut"];
export type SymbolDetail = Schemas["SymbolDetailOut"];
export type OutlineItem = Schemas["OutlineItemOut"];
export type FileItem = Schemas["FileStatusItemOut"];
export type FileStatus = FileItem["status"];
export type Workspace = Schemas["WorkspaceOut"];
export type Source = Schemas["SourceOut"];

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
  interface: "iface",
  enum: "enum",
  type_alias: "type",
  namespace: "ns",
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
