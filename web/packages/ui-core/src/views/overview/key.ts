import type { OverlayKind } from "./Overlay.tsx";

/** The query key of the module graph (`GET /graph/modules`). Every screen that asks for it builds its key
 * here, so the same question shares one answer. Live updates read the overlay as the last part. */
export const modulesKey = (
  ws: string | undefined,
  prefix: string,
  level: "folder" | "file" | "cluster",
  direct: boolean,
  minConfidence: "low" | "medium" | "high",
  cluster: string | undefined,
  overlay: OverlayKind,
) => ["modules", ws, prefix, level, direct, minConfidence, cluster, overlay] as const;

/** One folder's own files with nothing filtered or marked: the Overview after its box is opened, and the
 * Explorer's Project level. */
export const folderFilesKey = (ws: string | undefined, prefix: string) =>
  modulesKey(ws, prefix, "file", true, "low", undefined, "none");
