import { ApiError } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useMemo } from "react";
import { Button, Tree, TreeItem, TreeItemContent } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { type CodeSymbol, type FileItem, KIND_TAG } from "../../model.ts";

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

function Label({ caret, tag, children }: { caret: boolean; tag?: string; children: string }) {
  return (
    <>
      {caret ? (
        <Button slot="chevron" className="cx-tree-caret" aria-label="Expand or collapse">
          ▸
        </Button>
      ) : (
        <span className="cx-tree-caret" />
      )}
      {tag && <span className="cx-tag">{tag}</span>}
      <span className="cx-tree-name">{children}</span>
    </>
  );
}

function SymbolNode({ symbol, children }: { symbol: CodeSymbol; children?: ReactNode[] }) {
  return (
    <TreeItem id={symbol.id} textValue={symbol.name}>
      <TreeItemContent>
        <Label caret={Boolean(children?.length)} tag={KIND_TAG[symbol.kind] ?? symbol.kind}>
          {symbol.name}
        </Label>
      </TreeItemContent>
      {children}
    </TreeItem>
  );
}

function FileNode({ ws, file, expanded }: { ws: string; file: FileItem; expanded: boolean }) {
  const api = useApi();
  const outline = useQuery({
    queryKey: ["outline", ws, file.path],
    enabled: expanded,
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/outline", { params: { path: { ws }, query: { path: file.path } } })).data),
  });
  const name = file.path.split("/").pop() ?? file.path;
  return (
    <TreeItem id={`#file:${file.path}`} textValue={name}>
      <TreeItemContent>
        <Label caret>{name}</Label>
      </TreeItemContent>
      {outline.data && outline.data.items.length === 0 ? (
        <TreeItem key="empty" id={`#empty:${file.path}`} textValue="No symbols">
          <TreeItemContent>
            <span className="cx-empty">No symbols.</span>
          </TreeItemContent>
        </TreeItem>
      ) : outline.data ? (
        outline.data.items.map((s) => (
          <SymbolNode key={s.id} symbol={s}>
            {s.children.map((c) => (
              <SymbolNode key={c.id} symbol={c} />
            ))}
          </SymbolNode>
        ))
      ) : (
        <TreeItem key="loading" id={`#loading:${file.path}`} textValue="Loading">
          <TreeItemContent>
            <span className="cx-empty">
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

function FolderNode({ ws, folder, expanded }: { ws: string; folder: Folder; expanded: Set<string> }) {
  return (
    <TreeItem id={`#dir:${folder.path}`} textValue={folder.name}>
      <TreeItemContent>
        <Label caret>{`${folder.name}/`}</Label>
      </TreeItemContent>
      <Children ws={ws} folder={folder} expanded={expanded} />
    </TreeItem>
  );
}

function Children({ ws, folder, expanded }: { ws: string; folder: Folder; expanded: Set<string> }) {
  return (
    <>
      {[...folder.folders.values()].map((f) => (
        <FolderNode key={f.path} ws={ws} folder={f} expanded={expanded} />
      ))}
      {folder.files.map((f) => (
        <FileNode key={f.path} ws={ws} file={f} expanded={expanded.has(`#file:${f.path}`)} />
      ))}
    </>
  );
}

/** Folders, files and their symbols (VIEW-03). Symbols load when a file opens. */
export function FileTree(props: {
  ws: string;
  files: FileItem[];
  expanded: Set<string>;
  onExpandedChange: (keys: Set<string>) => void;
  selected?: string;
  onSelectSymbol: (id: string) => void;
}) {
  const root = useMemo(() => buildTree(props.files), [props.files]);
  return (
    <Tree
      aria-label="Files"
      className="cx-tree"
      selectionMode="single"
      selectedKeys={props.selected ? [props.selected] : []}
      expandedKeys={props.expanded}
      onExpandedChange={(keys) => props.onExpandedChange(new Set([...keys].map(String)))}
      onSelectionChange={(keys) => {
        const id = [...(keys as Set<string>)][0];
        if (id && !id.startsWith("#")) props.onSelectSymbol(id); // # marks folder, file and status rows
      }}
      renderEmptyState={() => <p className="cx-empty">No indexed files yet.</p>}
    >
      <Children ws={props.ws} folder={root} expanded={props.expanded} />
    </Tree>
  );
}
