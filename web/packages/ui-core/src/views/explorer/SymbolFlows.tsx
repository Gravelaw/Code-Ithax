import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { must, useApi } from "../../api.tsx";
import { ENTRY_WORD, entryKey } from "../entry.ts";
import { plural } from "../words.ts";
import { DisputedNote, useHiddenCalls } from "./disputed.tsx";
import { disputedParam, type Filters } from "./FocusFilters.tsx";

/** The flows that reach one symbol (ADPT-02, ADR-51): one per entry point among its callers within a few
 * calls, each the shortest call path, mains first. Each flow opens on the Flows screen, at this symbol. Of the filters only
 * "disputed" counts here: a flow is made of calls of medium confidence or more, or of every call with it on. */
export function SymbolFlows({ ws, id, filters }: { ws: string; id: string; filters: Filters }) {
  const api = useApi();
  const navigate = useNavigate();
  const [depth, setDepth] = useState(3);
  const disputed = "include_disputed" in disputedParam(filters);
  const query = { id, depth, ...(disputed ? { include_disputed: true, min_confidence: "low" } : {}) };
  const trace = useQuery({
    queryKey: ["flow-trace", ws, { through: id }, depth, disputed],
    queryFn: async () => must((await api.GET("/api/v1/ws/{ws}/flows/trace", { params: { path: { ws }, query } })).data),
  });
  const hidden = useHiddenCalls(ws, id, { ...filters, kinds: ["calls"] });
  const flows = trace.data?.flows ?? [];
  return (
    <section aria-label="Flows through this">
      <label className="cx-field-label">
        Calls deep
        <select className="cx-input" value={depth} onChange={(e) => setDepth(Number(e.target.value))}>
          {[1, 2, 3, 4, 5].map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
      </label>
      {trace.isError && <p className="cx-empty">Could not find the flows. {trace.error.message}</p>}
      {trace.data && flows.length === 0 && (
        <p className="cx-empty">
          {`No ${hidden > 0 ? "confirmed flow from where the program starts" : "place where the program starts"} reaches this within ${plural(depth, "call")}.`}
        </p>
      )}
      {trace.data && <DisputedNote count={hidden} />}
      {trace.data?.truncated && <p className="cx-faint">Not every flow is shown: lower the depth to see fewer.</p>}
      <ul className="cx-rel-list" aria-label="Flows">
        {flows.map((f) => {
          const calls = f.steps.length - 1;
          // One symbol can be several entry points (two routes on one view): the detail tells them apart.
          return (
            <li key={entryKey(f.entry)}>
              <button
                type="button"
                className="cx-edge-row"
                title={f.steps.map((s) => s.name).join(" → ")}
                onClick={() =>
                  navigate({
                    to: "/flows",
                    search: { entry: f.entry.id, step: id, depth, ...(disputed ? { disputed } : {}) },
                  })
                }
              >
                <span className="cx-tag">{ENTRY_WORD[f.entry.kind] ?? f.entry.kind}</span>{" "}
                <span className="cx-mono">{f.entry.name}</span>{" "}
                <span className="cx-faint">
                  {f.entry.detail ? `${f.entry.detail} · ` : ""}
                  {calls === 0
                    ? "is where it starts"
                    : `${plural(calls, f.edges.some((e) => e.passed) ? "step" : "call")} away`}
                  {f.confirmed ? " · run by a test" : ""}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
