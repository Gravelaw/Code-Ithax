import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import type { FileItem, OutlineItem } from "../../model.ts";
import { langName, num, plural } from "../words.ts";
import { FileCode } from "./FileCode.tsx";
import { KindTag } from "./KindTag.tsx";
import { OpenInEditor } from "./OpenInEditor.tsx";

/** A folder or file picked in the tree: a path, and whether it is a folder. */
export type Place = { path: string; folder: boolean };

const folderOf = (path: string) => (path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "");

function ShowInOverview({ path }: { path: string }) {
  const navigate = useNavigate();
  return (
    <Button className="cx-button" onPress={() => navigate({ to: "/overview", search: { path } })}>
      Show in Overview
    </Button>
  );
}

/** A folder: what is in it, by language, its folders and its own files, each opening the same way. */
function FolderSummary(props: { path: string; files: FileItem[]; onPick: (p: Place) => void }) {
  const under = props.files.filter((f) => !props.path || f.path.startsWith(`${props.path}/`));
  const strip = props.path ? props.path.length + 1 : 0;
  const folders = [
    ...new Set(
      under
        .map((f) => f.path.slice(strip))
        .filter((r) => r.includes("/"))
        .map((r) => r.split("/")[0] ?? ""),
    ),
  ].sort();
  const own = under.filter((f) => !f.path.slice(strip).includes("/"));
  const langs = [...new Set(under.map((f) => f.lang))].sort();
  const failed = under.filter((f) => f.status === "failed" || f.parse_errors > 0).length;
  const at = (name: string) => (props.path ? `${props.path}/${name}` : name);
  return (
    <section className="cx-place" aria-label={`Folder ${props.path || "the project root"}`}>
      <h2 className="cx-focus-title cx-mono">{props.path ? `${props.path}/` : "Project root"}</h2>
      <p className="cx-faint">
        {plural(under.length, "file")} in all
        {langs.length > 0 &&
          `: ${langs.map((l) => `${num(under.filter((f) => f.lang === l).length)} ${langName(l)}`).join(", ")}`}
        {failed > 0 && ` · ${plural(failed, "file")} could not be read in full`}
      </p>
      <div className="cx-place-actions">
        <ShowInOverview path={props.path} />
      </div>
      {folders.length > 0 && (
        <>
          <h3 className="cx-place-head">Folders</h3>
          <ul className="cx-place-list">
            {folders.map((name) => (
              <li key={name}>
                <button
                  type="button"
                  className="cx-link cx-mono"
                  onClick={() => props.onPick({ path: at(name), folder: true })}
                >
                  {name}/
                </button>{" "}
                <span className="cx-faint">
                  {plural(under.filter((f) => f.path.startsWith(`${at(name)}/`)).length, "file")}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {own.length > 0 && (
        <>
          <h3 className="cx-place-head">Files</h3>
          <ul className="cx-place-list">
            {own.map((f) => (
              <li key={f.path}>
                <button
                  type="button"
                  className="cx-link cx-mono"
                  onClick={() => props.onPick({ path: f.path, folder: false })}
                >
                  {f.path.slice(strip)}
                </button>{" "}
                <span className="cx-faint">{langName(f.lang)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="cx-faint">Pick a file to read its code.</p>
    </section>
  );
}

/** What is in a file, without a row for the file itself (its module). */
export const inFile = (items: OutlineItem[]): OutlineItem[] =>
  items.flatMap((s) => (s.kind === "module" ? [...inFile(s.children)] : [s]));

/** How many symbols a file defines, at every level. */
const countOf = (items: OutlineItem[]): number => items.reduce((n, s) => n + 1 + countOf(s.children), 0);

/** Symbols with what is in each below it, down to a class's methods. */
export function SymbolList({ items, onSelect }: { items: OutlineItem[]; onSelect: (id: string) => void }) {
  return (
    <ul className="cx-place-list">
      {items.map((s) => (
        <li key={s.id}>
          <KindTag kind={s.kind} className="cx-tag" />{" "}
          <button type="button" className="cx-link cx-mono" onClick={() => onSelect(s.id)}>
            {s.name}
          </button>
          {s.children.length > 0 && <SymbolList items={s.children} onSelect={onSelect} />}
        </li>
      ))}
    </ul>
  );
}

/** A file: its code, which is what a click on it asks for (owner, 2026-12-24), under a folded list of what it
 * defines, each opening in the inspector. */
function FileSummary(props: { ws: string; file: FileItem | undefined; path: string; onSelect: (id: string) => void }) {
  const api = useApi();
  const outline = useQuery({
    queryKey: ["outline", props.ws, props.path],
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/outline", { params: { path: { ws: props.ws }, query: { path: props.path } } }))
          .data,
      ),
  });
  const items = inFile(outline.data?.items ?? []);
  const count = countOf(items);
  return (
    <section className="cx-place" aria-label={`File ${props.path}`}>
      <h2 className="cx-focus-title cx-mono">{props.path}</h2>
      <p className="cx-faint">
        {props.file ? `${langName(props.file.lang)} · ` : ""}
        {outline.data ? (
          `${plural(count, "function, class or other name", "functions, classes and other names")} in it`
        ) : outline.isError ? (
          "Could not load what is in it."
        ) : (
          <span className="cx-wait">Loading its symbols.</span>
        )}
        {props.file?.error && ` · ${props.file.error}`}
      </p>
      <div className="cx-place-actions">
        <ShowInOverview path={folderOf(props.path)} />
        <OpenInEditor ws={props.ws} target={{ path: props.path }} />
      </div>
      {items.length > 0 && (
        <details className="cx-place-names">
          <summary>What is in this file</summary>
          <SymbolList items={items} onSelect={props.onSelect} />
        </details>
      )}
      <FileCode key={props.path} ws={props.ws} path={props.path} onSymbol={props.onSelect} />
    </section>
  );
}

/** What a folder or file row of the tree shows in the main pane, until a symbol is picked. */
export function PlaceSummary(props: {
  ws: string;
  place: Place;
  files: FileItem[];
  onPick: (p: Place) => void;
  onSelect: (id: string) => void;
}) {
  return props.place.folder ? (
    <FolderSummary path={props.place.path} files={props.files} onPick={props.onPick} />
  ) : (
    <FileSummary
      ws={props.ws}
      path={props.place.path}
      file={props.files.find((f) => f.path === props.place.path)}
      onSelect={props.onSelect}
    />
  );
}
