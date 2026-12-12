import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { parentLabel } from "./explorer/focus/layout.ts";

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

/** An edge as a sentence: "area calls Shape.scale", the target by the name the code uses when it is not
 * resolved to a symbol. */
export const edgeWords = (e: Edge) =>
  `${parentLabel(e.source)} ${KIND[e.kind] ?? e.kind} ${e.target ? parentLabel(e.target) : e.name}`;

function EdgeList({ label, sign, edges }: { label: string; sign: "+" | "−"; edges: Edge[] }) {
  const navigate = useNavigate();
  if (edges.length === 0) return null;
  return (
    <ul className="cx-rel-list" aria-label={label}>
      {edges.map((e) => (
        <li key={`${e.source}\n${e.kind}\n${e.target ?? e.name}\n${e.line}`}>
          <button
            type="button"
            className={`cx-edge-row ${sign === "+" ? "cx-diff-add" : "cx-diff-del"}`}
            title={`${e.source} → ${e.target ?? e.name}`}
            onClick={() => navigate({ to: "/explorer", search: { symbol: e.source } })}
          >
            <span aria-hidden="true">{sign}</span> <span className="cx-mono">{edgeWords(e)}</span>{" "}
            <span className="cx-faint">
              {`line ${e.line}`}
              {e.resolved === "name" || e.resolved === null ? " · by name only" : ""}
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
  const [draft, setDraft] = useState({ from: "HEAD", to: "" });
  const [asked, setAsked] = useState<{ from: string; to: string }>();
  const graph = useQuery({
    queryKey: ["graph-changes", ws, asked?.from, asked?.to, prefix],
    enabled: Boolean(asked),
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/history/graph", {
            params: {
              path: { ws },
              query: { from_rev: asked?.from ?? "HEAD", to_rev: asked?.to || "working", prefix },
            },
          })
        ).data,
      ),
  });
  const g = graph.data;
  const where = prefix ? ` under ${prefix}` : "";
  const between = asked ? `${asked.from} and ${asked.to || "the working folder"}` : "";
  return (
    <section aria-labelledby="cx-graph-changes-title">
      <h2 id="cx-graph-changes-title" className="cx-rel-head">
        Edges changed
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
          Compare edges
        </Button>
      </form>
      {!asked && (
        <p className="cx-faint">
          Calls, imports, reads, writes and bases that changed between two versions, in the files that differ.
        </p>
      )}
      {asked && graph.isFetching && !g && <p className="cx-empty">Comparing the files that changed.</p>}
      {graph.isError && <p className="cx-empty">Could not compare the edges. {graph.error.message}</p>}
      {g && (
        <>
          <p className="cx-faint">
            {g.total === 0
              ? `No edge added or removed between ${between}${where} (${g.files} ${g.files === 1 ? "file" : "files"} compared).`
              : `${g.added.length} added and ${g.removed.length} removed between ${between}${where}, in ${g.files} ${g.files === 1 ? "file" : "files"} compared.`}
            {g.truncated && " Not all are shown: choose a folder to see the rest."}
          </p>
          <EdgeList label="Edges added" sign="+" edges={g.added} />
          <EdgeList label="Edges removed" sign="−" edges={g.removed} />
        </>
      )}
    </section>
  );
}
