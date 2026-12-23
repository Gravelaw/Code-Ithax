import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { must, useApi } from "../../api.tsx";
import { num } from "../words.ts";

/** The reading order the folder's docs give (`GET /start-here`); the Overview shows its inspector only
 * when there is one. */
export function useStartHere(ws: string, folder: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["start-here", ws, folder],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/start-here", { params: { path: { ws }, query: { path: folder } } })).data),
    enabled: ws !== "",
    // The last folder's answer stands, marked as loading, while the next one loads, so the inspector does
    // not drop out and come back (and the graph reflow twice) on each folder change; never another
    // workspace's.
    placeholderData: (previous, query) => (query?.queryKey[1] === ws ? previous : undefined),
  });
}

type Why = { kind: "main" | "cli" | "route" | "imported"; name: string | null; count: number };

/** Why a step found in the code is a place to start (ADR-89), in a reader's words. */
export function whyText({ kind, name, count }: Why): string {
  const more = count > 1 ? ` and ${num(count - 1)} more` : "";
  if (kind === "imported") return `${num(count)} files import it`;
  if (kind === "main") return "a program starts here";
  return kind === "cli" ? `runs the command ${name}${more}` : `answers ${name}${more}`;
}

/** "Start here" (VIEW-01, ADR-80, ADR-89): the files and folders a folder's README links to, in its order, so
 * a person new to the project can follow the reading order its authors wrote. When the project's README gives
 * none, the files its programs start in and those most others import, each with the reason. */
export function StartHere({ ws, folder, onFolder }: { ws: string; folder: string; onFolder: (path: string) => void }) {
  const q = useStartHere(ws, folder);
  const steps = q.data?.steps ?? [];
  if (steps.length === 0) return null;
  return (
    <section
      className="cx-start-here"
      aria-labelledby="cx-start-here-title"
      aria-busy={q.isPlaceholderData || undefined}
    >
      <h2 id="cx-start-here-title" className="cx-start-title">
        Start here
      </h2>
      {/* Said in words, not by dimming, so the text keeps its contrast (WCAG 1.4.3). */}
      {q.isPlaceholderData && (
        <p className="cx-faint cx-wait">Loading this folder's reading order; this is the last one.</p>
      )}
      {/* Not found is also a README.md that is a link, which is never followed. */}
      {q.data?.source === "code" ? (
        <p className="cx-faint">
          Found in the code, as{" "}
          {q.data.found ? `${q.data.doc_path} links to no code` : `no ${q.data.doc_path} could be read here`}:
        </p>
      ) : (
        <p className="cx-faint">
          The reading order <span className="cx-mono">{q.data?.doc_path}</span> gives
          {q.data?.truncated ? ", its first 100 links" : ""}:
        </p>
      )}
      <ol className="cx-start-steps">
        {steps.map((s) => (
          <li key={s.path}>
            {s.kind === "file" && s.symbol_id ? (
              <Link to="/explorer" search={{ symbol: s.symbol_id }}>
                {s.label}
              </Link>
            ) : s.kind === "folder" ? (
              <button type="button" className="cx-link" onClick={() => onFolder(s.path)}>
                {s.label}
              </button>
            ) : (
              s.label
            )}{" "}
            <span className="cx-faint cx-mono">{s.kind === "folder" ? `${s.path}/` : s.path}</span>
            {s.why && <span className="cx-faint">: {whyText(s.why)}</span>}
          </li>
        ))}
      </ol>
    </section>
  );
}
