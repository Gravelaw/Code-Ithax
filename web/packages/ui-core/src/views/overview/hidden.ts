import { useCallback, useEffect, useRef, useState } from "react";

/** Owner's beta run: test folders link to almost everything, so their lines bury the rest. A box can be
 * hidden from the Overview; the list is kept per workspace in the browser. A hidden folder or file also
 * hides everything under it at any level (hiding `tests` hides `tests/unit` and its files); "." (the
 * folder box of the files in the project root) hides those files at the Files level, where their ids have
 * no "/"; a cluster is hidden by its own id. */
export function isHidden(id: string, hidden: readonly string[], level?: "folder" | "file" | "cluster"): boolean {
  return hidden.some(
    (h) =>
      id === h ||
      (h === "." ? level === "file" && !id.includes("/") : !h.startsWith("cluster:") && id.startsWith(`${h}/`)),
  );
}

const key = (ws: string) => `codeithax.overview.hidden.${ws}`;

function read(ws: string): string[] {
  try {
    const kept: unknown = JSON.parse(localStorage.getItem(key(ws)) ?? "[]");
    return Array.isArray(kept) ? kept.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

/** The boxes hidden in this workspace, and the ways to change them. */
export function useHidden(ws: string) {
  const [hidden, setHidden] = useState<string[]>(() => read(ws));
  // The latest list, so hide keeps one identity for the memoised boxes.
  const now = useRef(hidden);
  now.current = hidden;
  useEffect(() => setHidden(read(ws)), [ws]);
  const save = useCallback(
    (next: string[]) => {
      now.current = next;
      setHidden(next);
      if (next.length === 0) localStorage.removeItem(key(ws));
      else localStorage.setItem(key(ws), JSON.stringify(next));
    },
    [ws],
  );
  const hide = useCallback(
    (id: string) => {
      if (!now.current.includes(id)) save([...now.current, id]);
    },
    [save],
  );
  const show = useCallback((id: string) => save(now.current.filter((h) => h !== id)), [save]);
  const showAll = useCallback(() => save([]), [save]);
  return { hidden, hide, show, showAll, setAll: save };
}
