/** How many characters of a box's name fit on one line (200 px box, 12.5 px monospace, room for ×). */
export const LABEL_CHARS = 22;

/** A box's name cut to fit, always the same way: whole folder names from the end, after "…/", so every
 * long path starts at the box's left edge with its own folder or file in full. A last name too long on
 * its own keeps its end. */
export function fitLabel(label: string, max = LABEL_CHARS): string {
  if (label.length <= max) return label;
  const parts = label.split("/");
  let tail = parts.pop() ?? label;
  if (tail.length + 2 > max) return `…${tail.slice(-(max - 1))}`;
  for (let p = parts.pop(); p !== undefined && p.length + tail.length + 3 <= max; p = parts.pop())
    tail = `${p}/${tail}`;
  return `…/${tail}`;
}
