import { ApiError } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useMemo } from "react";
import { Button, Tree, TreeItem, TreeItemContent } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import type { FileItem, OutlineItem } from "../../model.ts";
import { type Bookmark, BookmarkMark, useBookmarkMarks } from "../bookmarks/BookmarkParts.tsx";
import { type Mark, type Marks, NoteMark, pathOf, useNoteMarks } from "../notes/marks.tsx";
import { type NodeStyle, StyleLabel, useNodeStyles } from "../styles/NodeStyles.tsx";
import { isFile, plural } from "../words.ts";
import { type Filters, NO_FILTERS, showsSymbol } from "./FocusFilters.tsx";
import { KindTag } from "./KindTag.tsx";
import { inFile } from "./PlaceSummary.tsx";

/** Open notes by symbol and path, for the markers on tree rows (NOTE-05). */
const MarksContext = createContext<Marks>({
  symbols: new Map(),
  heads: new Map(),
  blockLines: new Map(),
  paths: new Map(),
});
/** Custom labels, colours and tooltips by symbol, for symbol rows (ADPT-07). */
const StylesContext = createContext<Map<string, NodeStyle>>(new Map());
const BookmarksContext = createContext<Map<string, Bookmark>>(new Map());
/** The symbol the tree was asked to show, and how to open the class it is in once its file's outline is in. */
const RevealContext = createContext<{ id?: string; expanded: Set<string>; open?: (ids: string[]) => void }>({
  expanded: new Set(),
});

/** The row a symbol has: its own, or its file's for the file itself (its module). */
export const rowOf = (id: string) => (isFile(id) ? `#file:${pathOf(id)}` : id);

/** What is set on symbols, by the row each has in the tree. */
const useByRow = <T,>(of: Map<string, T>) => useMemo(() => new Map([...of].map(([id, v]) => [rowOf(id), v])), [of]);

type Folder = { name: string; path: string; folders: Map<string, Folder>; files: FileItem[] };

export function buildTree(files: FileItem[]): Folder {
  const root: Folder = { name: "", path: "", folders: new Map(), files: [] };
  for (const f of files) {
    const parts = f.path.split("/");
    let node = root;
    for (const part of parts.slice(0, -1)) {
      const path = node.path ? `${node.path}/${part}` : part;
      let next = node.folders.get(part);
      if (!next) {
        next = { name: part, path, folders: new Map(), files: [] };
        node.folders.set(part, next);
      }
      node = next;
    }
    node.files.push(f);
  }
  return root;
}

function Label({
  caret,
  kind,
  mark,
  style,
  bookmark,
  children,
}: {
  caret: boolean;
  kind?: string;
  mark?: Mark;
  style?: NodeStyle;
  bookmark?: Bookmark;
  children: string;
}) {
  return (
    <>
      {caret ? (
        <Button slot="chevron" className="cx-tree-caret" aria-label="Expand or collapse">
          ▸
        </Button>
      ) : (
        <span className="cx-tree-caret" />
      )}
      {kind && <KindTag kind={kind} className="cx-tag" />}
      <span className="cx-tree-name" title={style?.tooltip ?? undefined}>
        {children}
      </span>
      <StyleLabel style={style} />
      <NoteMark mark={mark} />
      <BookmarkMark mark={bookmark} />
    </>
  );
}

/** The outline rows that show under the Symbols and Language filters. A hidden symbol takes its own
 * row away, not its members: a shown method of a hidden class moves up a level. */
export function filterOutline(items: OutlineItem[], filters: Filters): OutlineItem[] {
  return items.flatMap((s) => {
    const children = filterOutline(s.children, filters);
    return showsSymbol(filters, s.kind, s.id) ? [{ ...s, children }] : children;
  });
}

/** The symbols a symbol is in, outermost first; none when it is not among these. */
function above(items: OutlineItem[], id: string): string[] | undefined {
  for (const s of items) {
    if (s.id === id) return [];
    const deeper = above(s.children, id);
    if (deeper) return [s.id, ...deeper];
  }
  return undefined;
}

/** A symbol and all that is in it, however deep: a method in a class, a class in a class. */
function SymbolNode({ symbol }: { symbol: OutlineItem }) {
  const marks = useContext(MarksContext);
  const style = useContext(StylesContext).get(symbol.id);
  const bookmark = useContext(BookmarksContext).get(symbol.id);
  return (
    <TreeItem id={symbol.id} textValue={symbol.name}>
      <TreeItemContent>
        <Label
          caret={symbol.children.length > 0}
          kind={symbol.kind}
          mark={marks.symbols.get(symbol.id)}
          style={style}
          bookmark={bookmark}
        >
          {symbol.name}
        </Label>
      </TreeItemContent>
      {symbol.children.map((c) => (
        <SymbolNode key={c.id} symbol={c} />
      ))}
    </TreeItem>
  );
}

function FileNode({
  ws,
  file,
  expanded,
  filters,
}: {
  ws: string;
  file: FileItem;
  expanded: boolean;
  filters: Filters;
}) {
  const api = useApi();
  const outline = useQuery({
    queryKey: ["outline", ws, file.path],
    enabled: expanded,
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/outline", { params: { path: { ws }, query: { path: file.path } } })).data),
  });
  const marks = useContext(MarksContext);
  // What was set on the file itself: its module has no row of its own.
  const own = `#file:${file.path}`;
  const style = useContext(StylesContext).get(own);
  const bookmark = useContext(BookmarksContext).get(own);
  const name = file.path.split("/").pop() ?? file.path;
  // The file's row stands for its module, which would only be one more row to open.
  const all = inFile(outline.data?.items ?? []);
  const items = filterOutline(all, filters);
  const rows = (list: OutlineItem[]): number => list.reduce((n, s): number => n + 1 + rows(s.children), 0);
  const hiddenRows = rows(all) - rows(items);
  // A method asked for shows under its class: the rows it is in open once the outline says which they are, also
  // when it is open already, since `open` ends the reveal and the person can then fold it.
  const want = useContext(RevealContext);
  const parents = want.id ? above(items, want.id)?.join("\n") : undefined;
  useEffect(() => {
    if (parents) want.open?.(parents.split("\n"));
  }, [parents, want]);
  return (
    <TreeItem id={`#file:${file.path}`} textValue={name}>
      <TreeItemContent>
        <Label caret mark={marks.paths.get(file.path)} style={style} bookmark={bookmark}>
          {name}
        </Label>
      </TreeItemContent>
      {outline.data && all.length === 0 ? (
        <TreeItem key="empty" id={`#empty:${file.path}`} textValue="No functions or classes">
          <TreeItemContent>
            <span className="cx-empty">No functions or classes.</span>
          </TreeItemContent>
        </TreeItem>
      ) : outline.data && items.length === 0 ? (
        <TreeItem key="filtered" id={`#filtered:${file.path}`} textValue="Nothing matches these filters">
          <TreeItemContent>
            <span className="cx-empty">Nothing matches these filters. Clear filters to see them all.</span>
          </TreeItemContent>
        </TreeItem>
      ) : outline.data ? (
        [
          ...items.map((s) => <SymbolNode key={s.id} symbol={s} />),
          ...(hiddenRows > 0
            ? [
                <TreeItem key="hidden" id={`#hidden:${file.path}`} textValue="Hidden by the filters">
                  <TreeItemContent>
                    <span className="cx-empty">
                      {plural(hiddenRows, "name is", "names are")} hidden by the Kinds filter.
                    </span>
                  </TreeItemContent>
                </TreeItem>,
              ]
            : []),
        ]
      ) : (
        <TreeItem key="loading" id={`#loading:${file.path}`} textValue="Loading">
          <TreeItemContent>
            <span className={outline.isError ? "cx-empty" : "cx-empty cx-wait"}>
              {!outline.isError
                ? "Loading."
                : outline.error instanceof ApiError && outline.error.problem.status === 404
                  ? "Not indexed."
                  : "Could not load what is in this file."}
            </span>
          </TreeItemContent>
        </TreeItem>
      )}
    </TreeItem>
  );
}

type Rows = { ws: string; folder: Folder; expanded: Set<string>; filters: Filters };

function FolderNode({ ws, folder, expanded, filters }: Rows) {
  const marks = useContext(MarksContext);
  return (
    <TreeItem id={`#dir:${folder.path}`} textValue={folder.name}>
      <TreeItemContent>
        <Label caret mark={marks.paths.get(folder.path)}>{`${folder.name}/`}</Label>
      </TreeItemContent>
      <Children ws={ws} folder={folder} expanded={expanded} filters={filters} />
    </TreeItem>
  );
}

function Children({ ws, folder, expanded, filters }: Rows) {
  return (
    <>
      {[...folder.folders.values()].map((f) => (
        <FolderNode key={f.path} ws={ws} folder={f} expanded={expanded} filters={filters} />
      ))}
      {folder.files.map((f) => (
        <FileNode key={f.path} ws={ws} file={f} expanded={expanded.has(`#file:${f.path}`)} filters={filters} />
      ))}
    </>
  );
}

/** Folders, files and their symbols (VIEW-03). Symbols load when a file opens. The Language filter
 * hides files (and folders left empty), the Symbols filter hides outline rows (VIEW-05). */
/** How many times the tree was drawn, for tests: a hover elsewhere must not draw its rows again (NFR-04). */
export const treeDraws = { count: 0 };

export function FileTree(props: {
  ws: string;
  files: FileItem[];
  filters?: Filters;
  expanded: Set<string>;
  onExpandedChange: (keys: Set<string>) => void;
  selected?: string;
  onSelectSymbol: (id: string) => void;
  /** The folder or file row picked, when no symbol is: the Explorer shows a summary of it. */
  selectedPath?: { path: string; folder: boolean };
  onSelectPath?: (path: string, folder: boolean) => void;
  /** A symbol to show: the class it is in opens through `onExpand` once its file's outline is loaded. */
  reveal?: string;
  onExpand?: (ids: string[]) => void;
}) {
  treeDraws.count++;
  const filters = props.filters ?? NO_FILTERS;
  const marks = useNoteMarks(props.ws, filters.hideLangs);
  const styles = useByRow(useNodeStyles(props.ws));
  const bookmarks = useByRow(useBookmarkMarks(props.ws));
  const shown = useMemo(
    () => props.files.filter((f) => !filters.hideLangs.includes(f.lang)),
    [props.files, filters.hideLangs],
  );
  const root = useMemo(() => buildTree(shown), [shown]);
  const hidden = props.files.length - shown.length;
  // The selected symbol stays in focus when the tree hides it, as the Focus graph keeps its focus.
  const want = useMemo(
    () => ({ id: props.reveal, expanded: props.expanded, open: props.onExpand }),
    [props.reveal, props.expanded, props.onExpand],
  );
  const picked = props.selected
    ? rowOf(props.selected)
    : props.selectedPath && `${props.selectedPath.folder ? "#dir:" : "#file:"}${props.selectedPath.path}`;
  const selectedHidden = Boolean(props.selected && filters.hideLangs.includes(props.selected.split(":", 1)[0] ?? ""));
  return (
    <MarksContext.Provider value={marks}>
      <StylesContext.Provider value={styles}>
        <BookmarksContext.Provider value={bookmarks}>
          <RevealContext.Provider value={want}>
            {hidden > 0 && (
              <p className="cx-faint">
                {plural(hidden, "file is", "files are")} hidden by the Language filter.
                {selectedHidden && " The selected one is among them; it stays in focus."}
              </p>
            )}
            <Tree
              aria-label="Files"
              className="cx-tree"
              selectionMode="single"
              escapeKeyBehavior="none" // Escape would empty the pick, which reads as a click on it
              selectedKeys={picked ? [picked] : []}
              expandedKeys={props.expanded}
              onExpandedChange={(keys) => props.onExpandedChange(new Set([...keys].map(String)))}
              onSelectionChange={(keys) => {
                // A click on the picked row empties the pick: the row still does what it does.
                const id = [...(keys as Set<string>)][0] ?? picked;
                if (id && !id.startsWith("#"))
                  props.onSelectSymbol(id); // # marks folder, file and status rows
                else if (id?.startsWith("#dir:")) props.onSelectPath?.(id.slice(5), true);
                else if (id?.startsWith("#file:")) props.onSelectPath?.(id.slice(6), false);
              }}
              renderEmptyState={() => (
                <p className="cx-empty">
                  {hidden > 0
                    ? "No files match these filters. Clear filters to see them all."
                    : "No code files to show here."}
                </p>
              )}
            >
              <Children ws={props.ws} folder={root} expanded={props.expanded} filters={filters} />
            </Tree>
          </RevealContext.Provider>
        </BookmarksContext.Provider>
      </StylesContext.Provider>
    </MarksContext.Provider>
  );
}
