import { ApiError } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { createContext, type ReactNode, useContext, useEffect, useMemo } from "react";
import { Button, Tree, TreeItem, TreeItemContent } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import type { CodeSymbol, FileItem } from "../../model.ts";
import { type Bookmark, BookmarkMark, useBookmarkMarks } from "../bookmarks/BookmarkParts.tsx";
import { type Mark, type Marks, NoteMark, useNoteMarks } from "../notes/marks.tsx";
import { type NodeStyle, StyleLabel, useNodeStyles } from "../styles/NodeStyles.tsx";
import { plural } from "../words.ts";
import { type Filters, NO_FILTERS, showsSymbol } from "./FocusFilters.tsx";
import { KindTag } from "./KindTag.tsx";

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
const RevealContext = createContext<{ id?: string; expanded: Set<string>; open?: (id: string) => void }>({
  expanded: new Set(),
});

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

type OutlineItem = CodeSymbol & { children: CodeSymbol[] };

/** The outline rows that show under the Symbols and Language filters. A hidden symbol takes its own
 * row away, not its members: a shown method of a hidden class moves up to the file's level. */
export function filterOutline(items: OutlineItem[], filters: Filters): OutlineItem[] {
  return items.flatMap((s) => {
    const children = s.children.filter((c) => showsSymbol(filters, c.kind, c.id));
    if (showsSymbol(filters, s.kind, s.id)) return [{ ...s, children }];
    return children.map((c) => ({ ...c, children: [] }));
  });
}

function SymbolNode({ symbol, children }: { symbol: CodeSymbol; children?: ReactNode[] }) {
  const marks = useContext(MarksContext);
  const style = useContext(StylesContext).get(symbol.id);
  const bookmark = useContext(BookmarksContext).get(symbol.id);
  return (
    <TreeItem id={symbol.id} textValue={symbol.name}>
      <TreeItemContent>
        <Label
          caret={Boolean(children?.length)}
          kind={symbol.kind}
          mark={marks.symbols.get(symbol.id)}
          style={style}
          bookmark={bookmark}
        >
          {symbol.name}
        </Label>
      </TreeItemContent>
      {children}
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
  const name = file.path.split("/").pop() ?? file.path;
  const items = outline.data ? filterOutline(outline.data.items, filters) : [];
  const rows = (list: OutlineItem[]) => list.reduce((n, s) => n + 1 + s.children.length, 0);
  const hiddenRows = outline.data ? rows(outline.data.items) - rows(items) : 0;
  // A method asked for shows under its class: the class row opens once the outline says which it is, also
  // when it is open already, since `open` ends the reveal and the person can then fold it.
  const want = useContext(RevealContext);
  const parent = want.id ? items.find((s) => s.children.some((c) => c.id === want.id))?.id : undefined;
  useEffect(() => {
    if (parent) want.open?.(parent);
  }, [parent, want]);
  return (
    <TreeItem id={`#file:${file.path}`} textValue={name}>
      <TreeItemContent>
        <Label caret mark={marks.paths.get(file.path)}>
          {name}
        </Label>
      </TreeItemContent>
      {outline.data && outline.data.items.length === 0 ? (
        <TreeItem key="empty" id={`#empty:${file.path}`} textValue="No symbols">
          <TreeItemContent>
            <span className="cx-empty">No symbols.</span>
          </TreeItemContent>
        </TreeItem>
      ) : outline.data && items.length === 0 ? (
        <TreeItem key="filtered" id={`#filtered:${file.path}`} textValue="No symbols match these filters">
          <TreeItemContent>
            <span className="cx-empty">No symbols match these filters. Clear filters to see them all.</span>
          </TreeItemContent>
        </TreeItem>
      ) : outline.data ? (
        [
          ...items.map((s) => (
            <SymbolNode key={s.id} symbol={s}>
              {s.children.map((c) => (
                <SymbolNode key={c.id} symbol={c} />
              ))}
            </SymbolNode>
          )),
          ...(hiddenRows > 0
            ? [
                <TreeItem key="hidden" id={`#hidden:${file.path}`} textValue="Hidden by the filters">
                  <TreeItemContent>
                    <span className="cx-empty">
                      {plural(hiddenRows, "symbol is", "symbols are")} hidden by the Symbols filter.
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
                  : "Could not load symbols."}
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
  onExpand?: (id: string) => void;
}) {
  treeDraws.count++;
  const filters = props.filters ?? NO_FILTERS;
  const marks = useNoteMarks(props.ws, filters.hideLangs);
  const styles = useNodeStyles(props.ws);
  const bookmarks = useBookmarkMarks(props.ws);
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
  const selectedHidden = Boolean(props.selected && filters.hideLangs.includes(props.selected.split(":", 1)[0] ?? ""));
  return (
    <MarksContext.Provider value={marks}>
      <StylesContext.Provider value={styles}>
        <BookmarksContext.Provider value={bookmarks}>
          <RevealContext.Provider value={want}>
            {hidden > 0 && (
              <p className="cx-faint">
                {plural(hidden, "file is", "files are")} hidden by the Language filter.
                {selectedHidden && " The selected symbol is among them; it stays in focus."}
              </p>
            )}
            <Tree
              aria-label="Files"
              className="cx-tree"
              selectionMode="single"
              selectedKeys={
                props.selected
                  ? [props.selected]
                  : props.selectedPath
                    ? [`${props.selectedPath.folder ? "#dir:" : "#file:"}${props.selectedPath.path}`]
                    : []
              }
              expandedKeys={props.expanded}
              onExpandedChange={(keys) => props.onExpandedChange(new Set([...keys].map(String)))}
              onSelectionChange={(keys) => {
                const id = [...(keys as Set<string>)][0];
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
