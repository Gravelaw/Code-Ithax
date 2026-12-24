import { Link } from "@tanstack/react-router";
import type { FileItem } from "../../model.ts";
import { useStartHere, whyText } from "../overview/StartHere.tsx";
import { langName, num, plural } from "../words.ts";
import type { Place } from "./PlaceSummary.tsx";

/** "6 files: 5 Python, 1 C++". */
export function filesByLanguage(files: FileItem[]): string {
  const counts = new Map<string, number>();
  for (const f of files) counts.set(f.lang, (counts.get(f.lang) ?? 0) + 1);
  const langs = [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  return `${plural(files.length, "file")}: ${langs.map(([l, n]) => `${num(n)} ${langName(l)}`).join(", ")}`;
}

/** What the project is, over the search of the app's first screen: its name, its README's first paragraph and
 * how much code it holds (owner, 2026-12-24: the first screen opens on the project). */
export function ProjectIntro({ ws, name, files }: { ws: string; name: string; files: FileItem[] }) {
  const about = useStartHere(ws, "").data?.about;
  return (
    <header className="cx-home">
      <h2 className="cx-title">{name}</h2>
      {about && <p className="cx-reading">{about}</p>}
      <p className="cx-faint">{filesByLanguage(files)}</p>
    </header>
  );
}

/** Steps listed: enough to begin with. The Overview lists them all. */
const FIRST = 6;

/** The files to read first (ADR-80, ADR-89), each opening its code, and the other ways in. */
export function WhereToStart({ ws, onPick }: { ws: string; onPick: (p: Place) => void }) {
  const steps = useStartHere(ws, "").data?.steps ?? [];
  return (
    <section className="cx-home" aria-label="Where to start">
      <h2>Where to start</h2>
      {steps.length > 0 && (
        <ol className="cx-start-steps">
          {steps.slice(0, FIRST).map((s) => (
            <li key={s.path}>
              <button
                type="button"
                className="cx-link"
                onClick={() => onPick({ path: s.path, folder: s.kind === "folder" })}
              >
                {s.label}
              </button>{" "}
              <span className="cx-faint">{s.why ? whyText(s.why) : s.label === s.path ? "" : s.path}</span>
            </li>
          ))}
        </ol>
      )}
      <p className="cx-faint">
        {steps.length > 0 ? "Or see" : "See"} <Link to="/overview">a map of the project</Link>, or{" "}
        <Link to="/flows">follow what it does step by step</Link>.
      </p>
    </section>
  );
}
