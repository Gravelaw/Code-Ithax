/** A line-by-line diff of two texts, for reviewing a summary draft against the README it would replace
 * (DOC-03). Longest common subsequence over lines; past `MAX_CELLS` comparisons it gives up on matching
 * and shows the old text removed and the new one added, which is still a correct, if long, diff. */
export type DiffLine = { kind: "same" | "add" | "del"; text: string };

export const MAX_CELLS = 4_000_000;

/** Lines of a text; a missing text has none, and a final newline adds no empty line. */
export function linesOf(text: string | null | undefined): string[] {
  if (!text) return [];
  const lines = text.split(/\r?\n/);
  if (lines.at(-1) === "") lines.pop();
  return lines;
}

export function lineDiff(before: string[], after: string[]): DiffLine[] {
  // Lines both texts start and end with need no table.
  let start = 0;
  while (start < before.length && start < after.length && before[start] === after[start]) start++;
  let endA = before.length;
  let endB = after.length;
  while (endA > start && endB > start && before[endA - 1] === after[endB - 1]) {
    endA--;
    endB--;
  }
  const head = before.slice(0, start).map((text): DiffLine => ({ kind: "same", text }));
  const tail = before.slice(endA).map((text): DiffLine => ({ kind: "same", text }));
  const a = before.slice(start, endA);
  const b = after.slice(start, endB);
  const n = a.length;
  const m = b.length;
  const mid: DiffLine[] = [];
  if (n * m > MAX_CELLS) {
    for (const text of a) mid.push({ kind: "del", text });
    for (const text of b) mid.push({ kind: "add", text });
    return [...head, ...mid, ...tail];
  }
  // len[i][j]: the longest common run of a[i..] and b[j..], kept in one flat array.
  const w = m + 1;
  const len = new Uint32Array((n + 1) * w);
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      len[i * w + j] =
        a[i] === b[j]
          ? (len[(i + 1) * w + j + 1] ?? 0) + 1
          : Math.max(len[(i + 1) * w + j] ?? 0, len[i * w + j + 1] ?? 0);
    }
  }
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      mid.push({ kind: "same", text: a[i] ?? "" });
      i++;
      j++;
    } else if ((len[(i + 1) * w + j] ?? 0) >= (len[i * w + j + 1] ?? 0)) {
      mid.push({ kind: "del", text: a[i] ?? "" });
      i++;
    } else {
      mid.push({ kind: "add", text: b[j] ?? "" });
      j++;
    }
  }
  for (; i < n; i++) mid.push({ kind: "del", text: a[i] ?? "" });
  for (; j < m; j++) mid.push({ kind: "add", text: b[j] ?? "" });
  return [...head, ...mid, ...tail];
}
