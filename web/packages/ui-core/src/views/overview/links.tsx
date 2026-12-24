import { BEND, BOX } from "./layout.ts";

type Corner = { x: number; y: number };

/** The line from box `a` to box `b` of a module drawing. One that closes a cycle (`back`) curves below the
 * row. Between the two bands a box can stand under or before the one that uses it: that line then runs in the
 * gap beside the column, or from left edge to right edge, never behind its own boxes. */
export function linkPath(a: Corner, b: Corner, back: boolean): string {
  if (!back && b.x <= a.x) {
    const [ya, yb, right] = [a.y + BOX.h / 2, b.y + BOX.h / 2, b.x + BOX.w];
    if (b.x === a.x) return `M${right} ${ya} C${right + BEND} ${ya}, ${right + BEND} ${yb}, ${right} ${yb}`;
    return `M${a.x} ${ya} C${a.x - BEND} ${ya}, ${right + BEND} ${yb}, ${right} ${yb}`;
  }
  const [x1, y1, x2, y2] = [a.x + BOX.w, a.y + BOX.h / 2, b.x, b.y + BOX.h / 2];
  const bend = back ? BOX.h * 2 : 0;
  return `M${x1} ${y1} C${x1 + BEND} ${y1 + bend}, ${x2 - BEND} ${y2 + bend}, ${x2} ${y2}`;
}

/** The middle of that line, where its count is written. */
export function linkMiddle(a: Corner, b: Corner, back: boolean): Corner {
  const beside = !back && a.x === b.x ? (BOX.w + BEND * 1.5) / 2 : 0;
  return { x: (a.x + b.x + BOX.w) / 2 + beside, y: (a.y + b.y + BOX.h) / 2 + (back ? BOX.h * 1.5 : 0) };
}

/** The head those lines end in, in user units, so a wide line keeps a small one, and in its line's colour:
 * `hot` for the lines of the picked box, `cycle` for a marked cycle. An id is per drawing: two can be on one page. */
export function LinkHead({ id, look = "" }: { id: string; look?: "" | "hot" | "cycle" }) {
  return (
    <marker
      id={id}
      viewBox="0 0 8 8"
      refX="7"
      refY="4"
      markerUnits="userSpaceOnUse"
      markerWidth="8"
      markerHeight="8"
      orient="auto"
    >
      <path d="M0 0 L8 4 L0 8 z" className={look ? `cx-mk cx-mk-${look}` : "cx-mk"} />
    </marker>
  );
}
