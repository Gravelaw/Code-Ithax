import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { createContext, useContext } from "react";
import { must, useApi } from "../../api.tsx";
import { disputedParam, type Filters } from "./FocusFilters.tsx";
import "./explorer.css";
import "../overview/overview.css";

/** Turns on "Show disputed calls". The Explorer provides it; without it a note says the count only. */
export const ShowDisputed = createContext<(() => void) | undefined>(undefined);

type SymbolDetail = components["schemas"]["SymbolDetailOut"];

/** The disputed calls a list of this symbol's callers (or callees) leaves out: none once they are shown, or
 * while the Edges filter hides calls altogether. An older server counts none. */
export function hiddenCalls(detail: SymbolDetail | undefined, filters: Filters, direction: "in" | "out"): number {
  if ("include_disputed" in disputedParam(filters) || !filters.kinds.includes("calls")) return 0;
  return detail?.disputed?.[`calls_${direction}`] ?? 0;
}

/** How many callers (or callees) of a symbol are known only by a disputed call, while the lists leave them
 * out; 0 once they are shown. Reads the symbol detail the inspector and the call cards read. */
export function useHiddenCalls(
  ws: string,
  id: string,
  filters: Filters,
  direction: "in" | "out" = "in",
  enabled = true,
): number {
  const api = useApi();
  const disputed = disputedParam(filters);
  const detail = useQuery({
    queryKey: ["symbol", ws, id, disputed],
    enabled,
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id, ...disputed } } })).data),
  });
  return hiddenCalls(detail.data, filters, direction);
}

/** Says that disputed calls are hidden from a list, with a button that shows them: a list without them must
 * not read as "nothing calls it". Nothing when none is hidden. */
export function DisputedNote({ count, direction = "in" }: { count: number; direction?: "in" | "out" }) {
  const show = useContext(ShowDisputed);
  if (count <= 0) return null;
  const n = count.toLocaleString("en");
  const what =
    direction === "in"
      ? count === 1
        ? "1 possible caller is"
        : `${n} possible callers are`
      : count === 1
        ? "1 possible call is"
        : `${n} possible calls are`;
  return (
    <p className="cx-warn-note">
      {what} hidden: a closer check of the code could not confirm {count === 1 ? "it" : "them"}.
      {show && (
        <>
          {" "}
          <button type="button" className="cx-link" onClick={show}>
            Show {count === 1 ? "it" : "them"}
          </button>
        </>
      )}
    </p>
  );
}
