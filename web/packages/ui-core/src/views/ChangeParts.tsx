import { Link } from "@tanstack/react-router";

/** The two parts of one question, what your edits do (owner, 2026-12-24): one entry in the menu, and a press
 * between them at the top of each. Impact opens on the uncommitted changes. */
export function ChangeParts({ at }: { at: "changes" | "impact" }) {
  return (
    <nav className="cx-segmented" aria-label="Your changes">
      <Link className="cx-seg-item" to="/changes" aria-current={at === "changes" ? "page" : undefined}>
        What changed
      </Link>
      <Link className="cx-seg-item" to="/impact" aria-current={at === "impact" ? "page" : undefined}>
        What it affects
      </Link>
    </nav>
  );
}
