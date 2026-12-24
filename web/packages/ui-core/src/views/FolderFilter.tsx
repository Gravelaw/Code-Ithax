import { useMemo } from "react";
import { useFiles } from "./files/FilesPane.tsx";

/** Narrows what a screen lists to a folder. A control of its own: a click in Files opens what it names, on every
 * screen (owner, 2026-12-24). A link can narrow to one file; it is a choice too, then. */
export function FolderFilter(props: { ws: string | undefined; value: string; onChange: (path: string) => void }) {
  const files = useFiles(props.ws).data;
  const folders = useMemo(() => {
    const found = new Set<string>();
    for (const f of files ?? [])
      for (let at = f.path.lastIndexOf("/"); at > 0; at = f.path.lastIndexOf("/", at - 1)) {
        const folder = f.path.slice(0, at);
        if (found.has(folder)) break;
        found.add(folder);
      }
    return [...found].sort();
  }, [files]);
  const { value } = props;
  return (
    <select
      aria-label="Folder"
      className="cx-input cx-folder-filter"
      value={value}
      onChange={(e) => props.onChange(e.target.value)}
    >
      <option value="">All folders</option>
      {value && !folders.includes(value) && <option value={value}>{value}</option>}
      {folders.map((f) => (
        <option key={f} value={f}>
          {f}
        </option>
      ))}
    </select>
  );
}
