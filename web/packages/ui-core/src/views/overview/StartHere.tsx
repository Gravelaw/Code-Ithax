import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { must, useApi } from "../../api.tsx";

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

/** "Start here" (VIEW-01, ADR-80): the files and folders a folder's README links to, in its order, so a
 * person new to the project can follow the reading order its authors wrote. Nothing shows when the folder
 * has no README or the README links to no indexed file. */
export function StartHere({ ws, folder, onFolder }: { ws: string; folder: string; onFolder: (path: string) => void }) {
  const q = useStartHere(ws, folder);
  const steps = q.data?.steps ?? [];
  if (steps.length === 0) return null;
  return (
    <section
      className={q.isPlaceholderData ? "cx-start-here cx-start-stale" : "cx-start-here"}
      aria-labelledby="cx-start-here-title"
      aria-busy={q.isPlaceholderData || undefined}
    >
      <h2 id="cx-start-here-title" className="cx-start-title">
        Start here
      </h2>
      <p className="cx-faint">
        The reading order <span className="cx-mono">{q.data?.doc_path}</span> gives
        {q.data?.truncated ? ", its first 100 links" : ""}:
      </p>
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
          </li>
        ))}
      </ol>
    </section>
  );
}
