import { useQuery } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useApi } from "../api.tsx";
import type { FileItem } from "../model.ts";
import { paletteKey } from "../shell/Shell.tsx";
import { useWorkspace } from "../workspace.ts";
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
        const page = (res.data as { items: FileItem[] }).items;
        all.push(...page);
        if (page.length < 500) return all;
      }
    },
  });
}

export function ExplorerScreen() {
  const { symbol } = route.useSearch();
  const navigate = useNavigate();
  const { workspace } = useWorkspace();
  const files = useFiles(workspace?.id);
  const select = (id: string) => navigate({ to: "/explorer", search: { symbol: id } });
  const ws = workspace?.id;
  const langs = [...new Set((files.data ?? []).map((f) => f.lang))].sort();
  return (
    <Panes
      title="Explorer"
      meta={files.data ? `${files.data.length} files indexed · ${paletteKey} for commands` : undefined}
      inspector={ws ? <SymbolInspector ws={ws} id={symbol} onSelect={select} /> : null}
    >
      {ws ? (
        <SymbolSearch ws={ws} langs={langs} selected={symbol} onSelect={select} />
      ) : (
        <p className="cx-empty">No workspace is open. Run `codeithax serve --open FOLDER`.</p>
      )}
    </Panes>
  );
}
