import { BOX } from "./layout.ts";

type Corner = { x: number; y: number };

/** The line from box `a` to box `b` of a module drawing; one that goes backwards curves below the row. */
export function linkPath(a: Corner, b: Corner, back: boolean): string {
  const [x1, y1, x2, y2] = [a.x + BOX.w, a.y + BOX.h / 2, b.x, b.y + BOX.h / 2];
  const bend = back ? BOX.h * 2 : 0;
  return `M${x1} ${y1} C${x1 + 60} ${y1 + bend}, ${x2 - 60} ${y2 + bend}, ${x2} ${y2}`;
}

/** The head those lines end in, in user units, so a wide line keeps a small one. An id is per drawing: two can
 * be on one page. */
export function LinkHead({ id }: { id: string }) {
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
      <path d="M0 0 L8 4 L0 8 z" className="cx-mk" />
    </marker>
  );
}
