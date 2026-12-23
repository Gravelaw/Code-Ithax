import { ApiError, type components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useRef, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { parentLabel } from "./explorer/focus/layout.ts";
import { num, plural } from "./words.ts";

type Edge = components["schemas"]["GraphChangeOut"];

/** The edge kinds in words, as the graph's legend names them. */
const KIND: Record<string, string> = {
  imports: "imports",
  calls: "calls",
  references: "references",
  reads: "reads",
  writes: "writes",
  inherits: "inherits from",
};

/** An edge as a sentence: "area calls Shape.scale", the target by the name the code uses when no symbol
 * is known for it. */
export const edgeWords = (e: Edge) =>
  `${symbolLabel(e.source)} ${KIND[e.kind] ?? e.kind} ${e.target ? symbolLabel(e.target) : e.name}`;

/** A symbol's name, or for a module (qualified name `<module>`) its file, unescaped. */
export function symbolLabel(id: string): string {
  const name = parentLabel(id);
  if (name !== "<module>") return name;
  const first = id.indexOf(":");
  const path = id.slice(first + 1, id.indexOf(":", first + 1));
  return path.replace(/%([0-9A-Fa-f]{2})/g, (_, hex: string) => String.fromCharCode(Number.parseInt(hex, 16)));
}

/** How sure the target is (ADR-56): none known, or the one indexed symbol of that name (a guess, as a
 * name-only call edge is low confidence); resolved in the file or through an import says nothing. */
export const targetNote = (e: Edge) =>
  e.target === null ? " · no symbol known" : e.resolved === "name" ? " · matched by name only" : "";

function EdgeList(props: { label: string; sign: "+" | "−"; edges: Edge[]; open: (e: Edge) => void }) {
  const { label, sign, edges, open } = props;
  if (edges.length === 0) return null;
  return (
    <ul className="cx-rel-list" aria-label={label}>
      {edges.map((e) => (
        <li key={`${e.source}\n${e.kind}\n${e.target ?? e.name}\n${e.line}`}>
          <button
            type="button"
            className={`cx-edge-row ${sign === "+" ? "cx-diff-add" : "cx-diff-del"}`}
            title={`${e.source} → ${e.target ?? e.name}`}
            onClick={() => void open(e)}
          >
            <span aria-hidden="true">{sign}</span> <span className="cx-mono">{edgeWords(e)}</span>{" "}
            <span className="cx-faint">
              {`line ${e.line}`}
              {targetNote(e)}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Edges added and removed between two versions (HIST-06, ADR-56; Screens.md "Changes"), in the files under
 * the screen's folder (`GET /history/graph`). Asked for on request: both versions of each changed file are
 * parsed. */
export function GraphChanges({ ws, prefix }: { ws: string; prefix: string }) {
  const api = useApi();
  const navigate = useNavigate();
  const [draft, setDraft] = useState({ from: "HEAD", to: "" });
  // Uses of names nothing in the project has: counted, and listed only when asked for.
  const [outside, setOutside] = useState(false);
  const [asked, setAsked] = useState<{ from: string; to: string }>();
  // Why the last edge clicked could not open: its source is not in the index now (deleted since, or only
  // in an older revision), or the check failed. Kept for the comparison it was clicked in only.
  const at = `${asked?.from}\n${asked?.to}\n${prefix}`;
  const [blocked, setBlocked] = useState<{ at: string; gone?: string; error?: string }>();
  const clicks = useRef(0);
  const open = async (e: Edge) => {
    // Only the latest click opens or explains itself.
    const n = ++clicks.current;
    setBlocked(undefined);
    try {
      // The client throws on an error answer: a 404 means the index has no such symbol.
      await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id: e.source } } });
    } catch (err) {
      if (n !== clicks.current) return;
      if (err instanceof ApiError && err.problem.status === 404) setBlocked({ at, gone: e.source });
      else
        setBlocked({
          at,
          error: `Could not open ${symbolLabel(e.source)}. ${err instanceof Error ? err.message : ""}`,
        });
      return;
    }
    if (n === clicks.current) void navigate({ to: "/explorer", search: { symbol: e.source } });
  };
  const gone = blocked?.at === at ? blocked.gone : undefined;
  const openError = blocked?.at === at ? blocked.error : undefined;
  const graph = useQuery({
    queryKey: ["graph-changes", ws, asked?.from, asked?.to, prefix, outside],
    placeholderData: (last, q) =>
      q && [ws, asked?.from, asked?.to, prefix].every((x, i) => q.queryKey[i + 1] === x) ? last : undefined,
    enabled: Boolean(asked),
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/history/graph", {
            params: {
              path: { ws },
              query: {
                from_rev: asked?.from ?? "HEAD",
                to_rev: asked?.to || "working",
                prefix,
                include_outside: outside,
              },
            },
          })
        ).data,
      ),
  });
  const g = graph.data;
  // The answer shown may still be the one from before the choice changed.
  const listed = graph.isPlaceholderData ? !outside : outside;
  const where = prefix ? ` under ${prefix}` : "";
  const between = asked ? `${asked.from} and ${asked.to || "the working folder"}` : "";
  return (
    <section className="cx-graph-changes" aria-labelledby="cx-graph-changes-title">
      <h2 id="cx-graph-changes-title" className="cx-rel-head">
        Connections changed
      </h2>
      <form
        className="cx-note-fields"
        onSubmit={(e) => {
          e.preventDefault();
          if (draft.from.trim()) setAsked({ from: draft.from.trim(), to: draft.to.trim() });
        }}
      >
        <label className="cx-field-label">
          From
          <input
            className="cx-input cx-mono"
            value={draft.from}
            onChange={(e) => setDraft({ ...draft, from: e.target.value })}
          />
        </label>
        <label className="cx-field-label">
          To
          <input
            className="cx-input cx-mono"
            value={draft.to}
            placeholder="The working folder"
            onChange={(e) => setDraft({ ...draft, to: e.target.value })}
          />
        </label>
        <Button type="submit" className="cx-button" isDisabled={!ws || !draft.from.trim() || graph.isFetching}>
          Compare connections
        </Button>
      </form>
      {!asked && (
        <p className="cx-faint">
          Which functions, classes and files started or stopped calling, importing or using each other between two
          versions.
        </p>
      )}
      {asked && graph.isFetching && !g && <p className="cx-empty">Comparing the files that changed.</p>}
      {graph.isError && <p className="cx-empty">Could not compare the connections. {graph.error.message}</p>}
      {g && (
        <>
          <p className="cx-faint">
            {g.total === 0
              ? `No connection added or removed between ${between}${where} (${plural(g.files, "file")} compared).`
              : `${num(g.added.length)} added and ${num(g.removed.length)} removed between ${between}${where}, in ${plural(g.files, "file")} compared.`}
            {g.truncated && " Not all are shown: choose a folder to see the rest."}
          </p>
          {g.outside > 0 && (
            <p className="cx-faint">
              {listed
                ? `${num(g.outside)} of them ${g.outside === 1 ? "uses a name" : "use names"} from outside the project, such as a library's.`
                : `${num(g.outside)} more ${g.outside === 1 ? "uses a name" : "use names"} from outside the project, such as a library's.`}{" "}
              <button type="button" className="cx-link" onClick={() => setOutside(!listed)}>
                {listed ? "Leave them out" : "Show them"}
              </button>
            </p>
          )}
          {gone && (
            <p className="cx-empty" role="status">
              {`${symbolLabel(gone)} is not in the index now, so it cannot open on the graph.`}
            </p>
          )}
          {openError && <p className="cx-empty">{openError}</p>}
          <EdgeList label="Connections added" sign="+" edges={g.added} open={open} />
          <EdgeList label="Connections removed" sign="−" edges={g.removed} open={open} />
        </>
      )}
    </section>
  );
}
