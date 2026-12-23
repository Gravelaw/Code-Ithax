import { KIND_TAG } from "../../model.ts";

/** What a kind tag stands for, in full words: the tag is short so that names line up. */
export const KIND_MEANS: Record<string, string> = {
  function: "function",
  method: "method: a function that belongs to a class",
  class: "class",
  struct: "struct",
  constant: "constant: a named value that is not meant to change",
  variable: "variable",
  attribute: "attribute: a value kept on a class or its objects",
  interface: "interface: the shape an object must have",
  enum: "enum: a fixed set of named values",
  type_alias: "type: a name for a type",
  namespace: "namespace: a named group of code",
  test: "test",
  module: "module: a whole file of code",
  import: "import",
  block: "block: a piece of code inside a function",
  cell: "notebook cell",
};

/** The short kind before a symbol's name ("fn", "mod"); its full word shows on hover. The graph's
 * Legend lists the common ones, for the keyboard, touch and a screen reader too. */
export function KindTag({ kind, className = "cx-kind-tag" }: { kind: string; className?: string }) {
  const tag = KIND_TAG[kind] ?? kind;
  const means = KIND_MEANS[kind];
  return (
    <abbr className={className} title={means}>
      {tag}
    </abbr>
  );
}
