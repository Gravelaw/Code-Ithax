import { useQuery } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { must, useApi } from "../api.tsx";
import type { FileItem } from "../model.ts";
import { useWorkspace } from "../workspace.ts";
import { paletteKey } from "./chrome.ts";
import { CodeSnippets } from "./explorer/CodeSnippets.tsx";
import { FileTree } from "./explorer/FileTree.tsx";
import { type Filters, FocusFilters, isNarrowed, NO_FILTERS, testsNarrowed } from "./explorer/FocusFilters.tsx";
import { FocusGraph } from "./explorer/FocusGraph.tsx";
import { type Place, PlaceSummary } from "./explorer/PlaceSummary.tsx";
import { SymbolInspector } from "./explorer/SymbolInspector.tsx";
import { SymbolSearch } from "./explorer/SymbolSearch.tsx";
import "./explorer/explorer.css";
import { Panes } from "./Panes.tsx";

const route = getRouteApi("/explorer");

/** All indexed files, page by page (the API caps a page at 500). */
export function useFiles(ws: string | undefined) {
  const api = useApi();
  return useQuery({
    queryKey: ["files", ws],
    enabled: Boolean(ws),
    queryFn: async () => {
      const all: FileItem[] = [];
      for (let offset = 0; ; offset += 500) {
        const res = await api.GET("/api/v1/ws/{ws}/files", {
          params: { path: { ws: ws ?? "" }, query: { limit: 500, offset } },
        });
        const data = must(res.data);
        all.push(...data.items);
        const total = Object.values(data.counts).reduce((a: number, b: number) => a + b, 0);
        if (all.length >= total || data.items.length === 0) return all;
      }
    },
  });
}

export function ExplorerScreen() {
  const { symbol, tab } = route.useSearch();
  const navigate = useNavigate();
  const { workspace, isSuccess: loaded, isError: failed } = useWorkspace();
  const files = useFiles(workspace?.id);
  const [expanded, setExpanded] = useState(new Set<string>());
  // The folder or file row last picked: shown in the main pane while no symbol is selected.
  const [place, setPlace] = useState<Place>();
  // One set of filters for the focus graph, the file tree and the inspector lists (Screens.md "Filter bar").
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  // The code of each use sits beside the graph (ADPT-06) until the person hides it.
  const [codeShown, setCodeShown] = useState(true);
  // The Tests filter reads each symbol's test state; loaded only while that filter is on.
  const api = useApi();
  const status = useQuery({
    queryKey: ["test-status", workspace?.id],
    enabled: Boolean(workspace) && testsNarrowed(filters),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/tests/status", { params: { path: { ws: workspace?.id ?? "" } } })).data)
        .symbols,
  });
  const applied: Filters = status.data ? { ...filters, status: status.data } : filters;
  const select = (id: string) => navigate({ to: "/explorer", search: { symbol: id } });
  // The key handler below is set up once; it reads the open symbol from here.
  const symbolRef = useRef(symbol);
  symbolRef.current = symbol;
  // A folder or file row's summary shows while no symbol is selected; a picked symbol keeps its graph,
  // so opening folders to reach another symbol does not lose it. Picked from a summary, the tree opens
  // down to it.
  const pick = (p: Place) => {
    setPlace(p);
    const parts = p.path.split("/");
    const open = parts.slice(0, p.folder ? parts.length : -1).map((_, i) => `#dir:${parts.slice(0, i + 1).join("/")}`);
    setExpanded((e) => new Set([...e, ...open, ...(p.folder ? [] : [`#file:${p.path}`])]));
  };
  const ws = workspace?.id;
  // Another workspace has other folders: its tree starts closed, with no folder or file picked.
  // biome-ignore lint/correctness/useExhaustiveDependencies: runs when the workspace changes
  useEffect(() => {
    setPlace(undefined);
    setExpanded(new Set());
  }, [ws]);
  const langs = [...new Set((files.data ?? []).map((f) => f.lang))].sort();
  const langCounts: [string, number][] = langs.map((l) => [l, (files.data ?? []).filter((f) => f.lang === l).length]);
  // F moves to the filter bar (Screens.md "Filter bar"), unless the person is typing somewhere.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.key !== "f" && e.key !== "r") || e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.closest("input, textarea, select, [contenteditable='true']") || t.isContentEditable)) return;
      // R reads the open symbol in Reading mode (spec: Core shortcuts).
      if (e.key === "r") {
        if (!symbolRef.current) return;
        e.preventDefault();
        navigate({ to: "/read", search: { symbol: symbolRef.current } });
        return;
      }
      const first = document.querySelector<HTMLElement>(".cx-filterbar button");
      if (!first) return;
      e.preventDefault();
      first.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [navigate]);
  return (
    <Panes
      title="Explorer"
      meta={files.data ? `${files.data.length} files indexed · ${paletteKey} for commands` : undefined}
      inspector={
        ws ? <SymbolInspector ws={ws} id={symbol} tab={tab} filters={applied} langs={langs} onSelect={select} /> : null
      }
      rail={
        ws && files.data ? (
          <FileTree
            ws={ws}
            files={files.data}
            filters={applied}
            expanded={expanded}
            onExpandedChange={setExpanded}
            selected={symbol}
            onSelectSymbol={select}
            selectedPath={place}
            onSelectPath={(path, folder) => setPlace({ path, folder })} // the row itself opens or closes
          />
        ) : null
      }
    >
      {ws ? (
        <>
          <SymbolSearch ws={ws} langs={langs} selected={symbol} onSelect={select} />
          {/* The bar stays while a filter is on, so the tree it narrows can always be cleared. */}
          {(symbol || isNarrowed(filters)) && <FocusFilters value={filters} langs={langCounts} onChange={setFilters} />}
          {status.isError && testsNarrowed(filters) && (
            <p className="cx-empty" role="alert">
              Could not load the test states, so the Tests filter hides nothing. {status.error.message}
            </p>
          )}
          {!symbol && place && files.data && (
            <PlaceSummary ws={ws} place={place} files={files.data} onPick={pick} onSelect={select} />
          )}
          {symbol && (
            <div className={codeShown ? "cx-graph-code" : undefined}>
              <FocusGraph
                ws={ws}
                id={symbol}
                filters={applied}
                onSelect={select}
                code={{ shown: codeShown, onChange: setCodeShown }}
              />
              {codeShown && <CodeSnippets ws={ws} id={symbol} filters={applied} langs={langs} onSelect={select} />}
            </div>
          )}
        </>
      ) : failed ? (
        <p className="cx-empty">Could not load the workspace list. Reload to try again.</p>
      ) : loaded ? (
        <p className="cx-empty">No workspace is open. Run `codeithax serve --open FOLDER`.</p>
      ) : null}
    </Panes>
  );
}
