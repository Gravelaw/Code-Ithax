import { useMutation } from "@tanstack/react-query";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { must, useApi } from "../../api.tsx";
import type { SymbolDetail } from "../../model.ts";
import { SyntaxText } from "../Syntax.tsx";
import type { Tok } from "../syntax.ts";
import { isFile } from "../words.ts";

// Names start with a letter or _, never right after a letter, digit or _ (so not inside 0x1f or 1e10).
export const IDENT = /(?<![\p{L}\p{M}\p{N}_])[\p{L}_][\p{L}\p{M}\p{N}_]*/gu;

/** A source line with each identifier clickable: a click asks the server what the name refers to. */
export function SourceLine({ toks = [], onName }: { toks: Tok[] | undefined; onName: (column: number) => void }) {
  // Where each token starts in the line, in characters, for the columns of the names in its plain runs.
  const starts: number[] = [];
  let width = 0;
  for (const t of toks) {
    starts.push(width);
    width += Array.from(t.t).length;
  }
  return (
    <SyntaxText toks={toks} plain={(text, i) => <Names key={i} text={text} from={starts[i] ?? 0} onName={onName} />} />
  );
}

/** A run of code whose names go to their definition; `from` is the run's first column, 0-based. */
function Names({ text, from, onName }: { text: string; from: number; onName: (column: number) => void }) {
  const parts: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(IDENT)) {
    const at = m.index ?? 0;
    if (at > last) parts.push(text.slice(last, at));
    // The server counts columns in characters, 1-based; Array.from counts code points, not UTF-16 units.
    const column = from + Array.from(text.slice(0, at)).length + 1;
    parts.push(
      // Out of the Tab order: every name in a block would be a stop. Keyboard users get the same
      // targets from the Relations and References lists.
      <button key={at} type="button" tabIndex={-1} className="cx-ident" onClick={() => onName(column)}>
        {m[0]}
      </button>,
    );
    last = at + m[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return <>{parts}</>;
}

/** Go to definition from a name in a symbol's code (the inspector's Code tab, Reading mode): `goTo` asks
 * what the name at a line and column refers to and opens it; `note` says why when nothing opens. */
export function useDefinition(ws: string, symbol: Pick<SymbolDetail, "id" | "path">, onSelect: (id: string) => void) {
  const api = useApi();
  // Both are about one symbol: opening another clears the note and drops an answer still on its way.
  const [said, setSaid] = useState<{ id: string; text: string | undefined }>();
  const setNote = (text: string | undefined) => setSaid({ id: symbol.id, text });
  const latest = useRef(0);
  // Leaving the symbol or the screen counts as a later click: an answer still on its way must not bring
  // the reader back, and coming back to the symbol starts afresh.
  // biome-ignore lint/correctness/useExhaustiveDependencies: it runs when the symbol changes
  useEffect(
    () => () => {
      latest.current += 1;
      setSaid(undefined);
    },
    [symbol.id],
  );
  // A file has no code around its names to open: only a symbol's code can lead out to what encloses it.
  const whole = symbol.id === symbol.path || isFile(symbol.id);
  const isLatest = (v: { click: number }) => v.click === latest.current;
  const lookUp = useMutation({
    mutationFn: async ({ line, column }: { line: number; column: number; click: number }) =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/definition", {
            params: { path: { ws }, query: { path: symbol.path, line, column } },
          })
        ).data,
      ),
    onSuccess: (d, vars) => {
      if (!isLatest(vars)) return;
      if (whole && d.match === "enclosing") {
        setNote(d.name ? `No definition found for ${d.name}.` : undefined);
      } else if (d.symbol && d.symbol.id !== symbol.id && d.match !== "none") {
        setNote(undefined);
        onSelect(d.symbol.id);
      } else if (d.symbol) {
        // Resolved to this same symbol: its own name, or a recursive call.
        setNote(
          d.match === "reference" ? `${d.name} calls this symbol itself.` : `${d.name ?? "This"} is defined here.`,
        );
      } else if (d.match === "reference") {
        setNote(`${d.name} is ${d.how === "external" ? "from a library" : "not resolved by the index"}.`);
      } else if (d.match === "definition") {
        setNote(`${d.name ?? "This"} is defined here.`);
      } else {
        setNote(d.name ? `No definition found for ${d.name}.` : undefined);
      }
    },
    onError: (e, vars) => {
      if (isLatest(vars)) setNote(`Could not look up that name. ${e.message}`);
    },
  });
  const goTo = (line: number, column: number) => {
    latest.current += 1;
    lookUp.mutate({ line, column, click: latest.current });
  };
  return { note: said?.id === symbol.id ? said.text : undefined, goTo };
}
