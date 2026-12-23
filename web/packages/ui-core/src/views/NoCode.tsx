import { Link } from "@tanstack/react-router";
import { useLiveJob } from "../live.ts";

/** What a screen of code says when the workspace has none: still reading it, or nothing it can read, and
 * what to do about it. */
export function NoCode({ ws }: { ws: string }) {
  if (useLiveJob(ws, "index")) return <p className="cx-empty">Reading the files of this folder.</p>;
  return (
    <section className="cx-empty" aria-label="No code found">
      <p>No code found in this folder.</p>
      <p>
        Code-Ithax reads Python, JavaScript, TypeScript, C and C++ files and Jupyter notebooks. Files named in a
        .gitignore are left out. If your code is in another folder, open that one from{" "}
        <Link to="/workspaces" className="cx-link">
          Workspaces
        </Link>
        ; code you add here shows up by itself.
      </p>
    </section>
  );
}
