import { useQuery } from "@tanstack/react-query";
import { create } from "zustand";
import { persist } from "zustand/middleware";
import { must, useApi } from "./api.tsx";
import type { Workspace } from "./model.ts";

type Chosen = { chosen?: string; choose: (id: string | undefined) => void };

/** The workspace the person opened on Workspaces, kept in the browser between visits. */
export const useChosenWorkspace = create<Chosen>()(
  persist((set) => ({ choose: (chosen) => set({ chosen }) }), { name: "codeithax.workspace" }),
);

/** The open workspace: the one chosen on Workspaces while the server has it open, otherwise the first. */
export function useWorkspace(enabled = true) {
  const api = useApi();
  const chosen = useChosenWorkspace((s) => s.chosen);
  const q = useQuery({
    queryKey: ["workspaces"],
    queryFn: async (): Promise<Workspace[]> => must((await api.GET("/api/v1/ws")).data),
    enabled,
  });
  return { ...q, workspace: q.data?.find((w) => w.id === chosen) ?? q.data?.[0] };
}
