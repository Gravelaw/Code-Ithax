import { useQuery } from "@tanstack/react-query";
import { must, useApi } from "./api.tsx";
import type { Workspace } from "./model.ts";

/** The open workspace. One per window for now: the first the server has open. */
export function useWorkspace(enabled = true) {
  const api = useApi();
  const q = useQuery({
    queryKey: ["workspaces"],
    queryFn: async (): Promise<Workspace[]> => must((await api.GET("/api/v1/ws")).data),
    enabled,
  });
  return { ...q, workspace: q.data?.[0] };
}
