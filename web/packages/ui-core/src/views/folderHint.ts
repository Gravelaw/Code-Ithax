import { useQuery } from "@tanstack/react-query";
import { must, useApi } from "../api.tsx";

/** The folder that holds most of the first files listed: the example in a "Folder or file" box comes
 * from the open project instead of a made-up `src/app`. */
export function folderOf(paths: string[]): string | undefined {
  const count = new Map<string, number>();
  for (const p of paths) {
    const slash = p.indexOf("/");
    if (slash > 0) {
      const top = p.slice(0, slash);
      count.set(top, (count.get(top) ?? 0) + 1);
    }
  }
  let best: string | undefined;
  for (const [top, n] of count) if (best === undefined || n > (count.get(best) ?? 0)) best = top;
  return best;
}

/** A placeholder for a "Folder or file" box: a folder of this workspace, or the whole workspace. */
export function useFolderHint(ws: string | undefined, suffix = ""): string {
  const api = useApi();
  const files = useQuery({
    queryKey: ["folder-hint", ws],
    enabled: Boolean(ws),
    staleTime: 5 * 60_000,
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/files", { params: { path: { ws: ws ?? "" }, query: { limit: 200 } } })).data,
      ).items.map((f) => f.path),
  });
  const top = files.data ? folderOf(files.data) : undefined;
  return `${top ? `for example ${top}` : "All of the workspace"}${suffix}`;
}
