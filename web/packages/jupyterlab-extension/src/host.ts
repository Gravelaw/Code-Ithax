/**
 * What the JupyterLab extension works out without JupyterLab (NB-04, NB-05, ADR-65 addendum 2): the
 * page's address, a cell's symbol, a cell's open notes. The extension frames `/codeithax/panel`, which
 * shows ui-core's screens, and moves it with `show` and `follow` messages (`ui-core/src/panel/follow.ts`).
 */

/** The page that shows one of ui-core's screens, under Jupyter's base URL. */
export function panelUrl(base: string, to: string): string {
  const root = base.endsWith("/") ? base : `${base}/`;
  return `${root}codeithax/panel?to=${encodeURIComponent(to)}`;
}

/** The graph and code view on a symbol. */
export function graphOf(symbol: string): string {
  return `/explorer?symbol=${encodeURIComponent(symbol)}&view=split`;
}

export type OutlineItem = { id: string; qualname: string; kind?: string };

/**
 * A code cell's symbol in the notebook's outline (`GET /outline?path=`): the item named `cell[<id>]`
 * after the cell's nbformat ID. Only in an older notebook, whose cells the index names by a fingerprint
 * of their code (no outline cell carries any of the notebook's cell IDs), the code cell at the same place
 * among the notebook's code cells, while there are as many as the index has. A cell added since the last
 * save has none: it is not indexed yet.
 */
export function cellSymbol(
  items: OutlineItem[],
  cellId: string,
  codeIndex: number,
  cellIds: readonly string[],
): string | undefined {
  const cells = items.filter((i) => i.qualname.startsWith("cell[") && !i.qualname.includes("."));
  const named = cells.find((c) => c.qualname === `cell[${cellId}]`);
  if (named) return named.id;
  // By place only while the cells are the saved ones: an inserted or removed cell shifts every place below.
  const byId = cells.some((c) => cellIds.some((id) => c.qualname === `cell[${id}]`));
  return byId || cells.length !== cellIds.length ? undefined : cells[codeIndex]?.id;
}

/** How many open notes each symbol of a notebook has, counting a note on a definition inside a cell, or
 * on a block of it, as the cell's (`cell[<id>].load_data` and `.../for[1]` belong to `cell[<id>]`). */
export function notesPerCell(notes: { anchor_symbol: string | null }[]): Map<string, number> {
  const out = new Map<string, number>();
  for (const n of notes) {
    const at = n.anchor_symbol?.match(/^(.*?:cell\[[^\]]*\])/)?.[1];
    if (at) out.set(at, (out.get(at) ?? 0) + 1);
  }
  return out;
}

/** The words of a cell's note marker. */
export function notesLabel(n: number): string {
  return n === 1 ? "1 open note" : `${n} open notes`;
}
