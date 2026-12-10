import { useQuery } from "@tanstack/react-query";
import { useApi } from "./api.tsx";
import type { Workspace } from "./model.ts";

/** The open workspace. One per window for now: the first the server has open. */
export function useWorkspace(enabled = true) {
  const api = useApi();
  const q = useQuery({
    queryKey: ["workspaces"],
    queryFn: async () => ((await api.GET("/api/v1/ws")).data ?? []) as Workspace[],
    enabled,
  });
  return { ...q, workspace: q.data?.[0] };
}
