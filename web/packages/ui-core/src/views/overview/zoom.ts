/** Zoom steps for the Overview drawing (owner's beta run: the only way to zoom was the browser's). */
export const MIN_ZOOM = 0.25;
export const MAX_ZOOM = 2;
export const ZOOMS: readonly number[] = [MIN_ZOOM, 0.33, 0.5, 0.67, 0.8, 1, 1.25, 1.5, MAX_ZOOM];

/** The next step in (`+1`) or out (`-1`) from any zoom, staying at the ends. */
export function stepZoom(zoom: number, dir: 1 | -1): number {
  if (dir > 0) return ZOOMS.find((z) => z > zoom + 0.001) ?? MAX_ZOOM;
  return [...ZOOMS].reverse().find((z) => z < zoom - 0.001) ?? MIN_ZOOM;
}

/** The zoom that fits a drawing of `w` by `h` into a box of `boxW` by `boxH`: never larger than 1, so a
 * small graph is not blown up, and never below the smallest step. */
export function fitZoom(w: number, h: number, boxW: number, boxH: number): number {
  if (w <= 0 || h <= 0 || boxW <= 0 || boxH <= 0) return 1;
  return Math.max(MIN_ZOOM, Math.min(1, boxW / w, boxH / h));
}
