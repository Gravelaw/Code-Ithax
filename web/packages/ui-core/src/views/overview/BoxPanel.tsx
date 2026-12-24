import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { memo, type ReactNode, useEffect, useRef, useState } from "react";
import { SelectionIndicator, Tab, TabList, TabPanel, Tabs } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { NO_FILTERS } from "../explorer/FocusFilters.tsx";
import { OpenInEditor } from "../explorer/OpenInEditor.tsx";
import { SymbolList } from "../explorer/PlaceSummary.tsx";
import { useDefinition } from "../explorer/SourceNames.tsx";
import { SymbolInspector } from "../explorer/SymbolInspector.tsx";
import { useFiles } from "../files/FilesPane.tsx";
import { MarkedLines } from "../MarkedCode.tsx";
import { langName, num, plural } from "../words.ts";
import { mergeEdges } from "./layout.ts";
import { clusterNames } from "./names.ts";

type Level = "folder" | "file" | "cluster";
type Confidence = "low" | "medium" | "high";
/** What the pane was taken to from its box: a file of a folder, or a symbol in the code. */
type Step = { file: string } | { symbol: string };

/** Rows a list shows before its Show all. */
const LISTED = 8;
/** Lines of a file shown at first, and added by each Show more. */
export const LINES = 400;
/** The server's cap on the boxes of one graph. */
const MOST = 2000;
const NO_MARKS = new Map<number, never>();

const parentOf = (path: string) => (path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : ".");

/** A heading and its rows, the first few until the person asks for all. */
function Rows<T>(props: { title: string; items: T[]; none: string; row: (item: T) => ReactNode }) {
  const [all, setAll] = useState(false);
  const { title, items } = props;
  return (
    <section aria-label={title}>
      <h3 className="cx-place-head">
        {title} {items.length > 0 && <span className="cx-faint">{num(items.length)}</span>}
      </h3>
      {items.length === 0 && <p className="cx-faint">{props.none}</p>}
      <ul className="cx-rel-list">{(all ? items : items.slice(0, LISTED)).map(props.row)}</ul>
      {items.length > LISTED && (
        <button type="button" className="cx-link" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${num(items.length)}`}
        </button>
      )}
    </section>
  );
}

/** The whole project's boxes of a level and the links between them. The drawing leaves out what is hidden or
 * outside the folder it shows. */
function useWhole(ws: string, level: Level, confidence: Confidence, enabled = true) {
  const api = useApi();
  return useQuery({
    queryKey: ["modules", ws, "whole", level, confidence],
    enabled,
    queryFn: async () => {
      const query = { prefix: "", level, min_confidence: confidence, limit: MOST };
      const data = must((await api.GET("/api/v1/ws/{ws}/graph/modules", { params: { path: { ws }, query } })).data);
      return { nodes: data.nodes, links: mergeEdges(data.edges), truncated: data.truncated };
    },
  });
}

type RelationsProps = {
  ws: string;
  id: string;
  level: Level;
  confidence: Confidence;
  name: (id: string) => string;
  root: string;
  onBox: (id: string, level: Level) => void;
};

/** What a folder, file or cluster uses and what uses it in the whole project, most uses first. */
function Relations({ ws, id, level, confidence, name, root, onBox }: RelationsProps) {
  const whole = useWhole(ws, level, confidence);
  if (whole.isError) return <p className="cx-empty">Could not load what it uses. {whole.error.message}</p>;
  if (!whole.data) return <p className="cx-empty cx-wait">Loading what it uses.</p>;
  const { nodes, links, truncated } = whole.data;
  // Two clusters can share a name, one of them off the drawing: all their names are from here.
  const names = clusterNames(nodes, root);
  const label = (x: string) => names.get(x) ?? name(x);
  if (truncated && !nodes.some((n) => n.id === id))
    return (
      <p className="cx-empty">
        Not counted for this {level}: only the {num(MOST)} {level}s with the most symbols are. Open one of its symbols
        for what that uses.
      </p>
    );
  // Links left out by the filter are not links that do not exist.
  const filtered = "None this certain. Choose All edges under Filters to count the rest.";
  const list = (title: string, none: string, mine: typeof links, other: "src" | "dst") => (
    <Rows
      title={title}
      none={confidence === "low" ? none : filtered}
      items={mine.sort((a, b) => b.count - a.count)}
      row={(l) => (
        <li key={l[other]}>
          <button
            type="button"
            className="cx-edge-row"
            title={l.kinds.join(", ")}
            onClick={() => onBox(l[other], level)}
          >
            <span className="cx-mono">{label(l[other])}</span>
            <span className="cx-faint">{plural(l.count, "use")}</span>
          </button>
        </li>
      )}
    />
  );
  return (
    <>
      {list(
        "Uses",
        "Nothing else in this project.",
        links.filter((l) => l.src === id),
        "dst",
      )}
      {list(
        "Used by",
        "Nothing found in this project.",
        links.filter((l) => l.dst === id),
        "src",
      )}
      {truncated && (
        <p className="cx-faint">
          Counted among the {num(MOST)} {level}s with the most symbols.
        </p>
      )}
    </>
  );
}

/** A file's code from its first line, each name a way to its definition. */
function FileCode({ ws, path, onSymbol }: { ws: string; path: string; onSymbol: (id: string) => void }) {
  const api = useApi();
  // In parts of their own, as the server gives at most 5,000 lines at a time.
  const source = useInfiniteQuery({
    queryKey: ["source", ws, path, "parts"],
    initialPageParam: 1,
    queryFn: async ({ pageParam: start }) => {
      const query = { path, start, end: start + LINES - 1 };
      return must((await api.GET("/api/v1/ws/{ws}/source", { params: { path: { ws }, query } })).data);
    },
    getNextPageParam: (last) => (last.end_line < last.total_lines ? last.end_line + 1 : undefined),
  });
  const { note, goTo } = useDefinition(ws, { id: path, path }, onSymbol);
  if (source.isError && !source.data)
    return <p className="cx-empty">Could not load the code. {source.error.message}</p>;
  const parts = source.data?.pages ?? [];
  const last = parts.at(-1);
  if (!last) return <p className="cx-empty cx-wait">Loading the code.</p>;
  const lines = parts.flatMap((p) => p.lines);
  const total = last.total_lines;
  if (total === 0) return <p className="cx-empty">This file is empty.</p>;
  return (
    <>
      {parts.some((p) => p.stale) && (
        <p className="cx-faint">The file changed since it was indexed: lines may be off.</p>
      )}
      <p className="cx-faint">Click a name to go to its definition.</p>
      {note && <p role="status">{note}</p>}
      <MarkedLines
        label={`Code of ${path}`}
        start={1}
        lines={lines}
        marks={NO_MARKS}
        path={path}
        onName={goTo}
        scroll
      />
      {source.isError && <p role="status">Could not load more of the code. {source.error.message}</p>}
      {source.hasNextPage && (
        <button
          type="button"
          className="cx-button"
          disabled={source.isFetchingNextPage}
          onClick={() => void source.fetchNextPage()}
        >
          Show more ({num(lines.length)} of {num(total)} lines)
        </button>
      )}
    </>
  );
}

/** A file: its code first, then the symbols in it and what it uses. */
function FileDetails(props: { path: string; onSymbol: (id: string) => void; relations: ReactNode; ws: string }) {
  const { ws, path, onSymbol } = props;
  const api = useApi();
  const navigate = useNavigate();
  const lang = useFiles(ws).data?.find((f) => f.path === path)?.lang;
  const outline = useQuery({
    queryKey: ["outline", ws, path],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/outline", { params: { path: { ws }, query: { path } } })).data),
  });
  const items = outline.data?.items ?? [];
  const file = items.find((s) => s.kind === "module");
  // What is in the file, without a row for the file itself.
  const symbols = items.flatMap((s) => (s === file ? s.children : [s]));
  return (
    <>
      <h2 className="cx-symbol-name">{path}</h2>
      {lang && <p className="cx-faint">{langName(lang)}</p>}
      <div className="cx-place-actions">
        <button
          type="button"
          className="cx-button"
          onClick={() => navigate({ to: "/explorer", search: file ? { symbol: file.id } : { in: path } })}
        >
          Open in Explorer
        </button>
        <OpenInEditor ws={ws} target={{ path }} />
      </div>
      <Tabs className="cx-tabs">
        <div className="cx-tabrow">
          <TabList aria-label="File views" className="cx-tablist">
            {["Code", "Symbols", "Relations"].map((label) => (
              <Tab key={label} id={label} className="cx-tab">
                <SelectionIndicator className="cx-tab-line" />
                {label}
              </Tab>
            ))}
          </TabList>
        </div>
        <TabPanel id="Code">
          <FileCode ws={ws} path={path} onSymbol={onSymbol} />
        </TabPanel>
        <TabPanel id="Symbols">
          {outline.isError && <p className="cx-empty">Could not load its symbols. {outline.error.message}</p>}
          {outline.isPending && <p className="cx-empty cx-wait">Loading its symbols.</p>}
          {outline.data && symbols.length === 0 && (
            <p className="cx-empty">No functions, classes or other symbols in it.</p>
          )}
          {symbols.length > 0 && <SymbolList items={symbols} onSelect={onSymbol} />}
        </TabPanel>
        <TabPanel id="Relations">{props.relations}</TabPanel>
      </Tabs>
    </>
  );
}

/** A folder's own files, or a cluster's wherever they are. */
function FilesIn({ ws, id, level, onFile }: { ws: string; id: string; level: Level; onFile: (path: string) => void }) {
  const api = useApi();
  const files = useFiles(ws);
  const clusters = useQuery({
    queryKey: ["clusters", ws],
    enabled: level === "cluster",
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/clusters", { params: { path: { ws }, query: { prefix: "" } } })).data),
  });
  const q = level === "cluster" ? clusters : files;
  if (q.isError) return <p className="cx-empty">Could not load its files. {q.error.message}</p>;
  if (!q.data) return <p className="cx-empty cx-wait">Loading its files.</p>;
  const paths =
    level === "cluster"
      ? (clusters.data?.clusters.find((c) => `cluster:${c.id}` === id)?.members ?? [])
      : (files.data ?? []).map((f) => f.path).filter((p) => parentOf(p) === id);
  return (
    <Rows
      title="Files"
      none="No files right in it."
      items={paths}
      row={(p) => (
        <li key={p}>
          <button type="button" className="cx-edge-row cx-mono" title={p} onClick={() => onFile(p)}>
            {level === "cluster" ? p : p.slice(p.lastIndexOf("/") + 1)}
          </button>
        </li>
      )}
    />
  );
}

/** How big a box is. A cluster in the whole project, as its list of files is: the drawing counts only what is
 * in the folder it shows. */
function Size(props: { ws: string; box: { id: string; files: number; symbols: number }; level: Level }) {
  const { ws, box, level } = props;
  const whole = useWhole(ws, level, "low", level === "cluster");
  const size = level === "cluster" ? whole.data?.nodes.find((n) => n.id === box.id) : box;
  if (!size) return whole.isPending ? <p className="cx-faint">Counting its files.</p> : null;
  return (
    <p className="cx-faint">
      {plural(size.files, "file")} · {plural(size.symbols, "symbol")}
    </p>
  );
}

/** How many times the details were drawn, for the test that a hover on the map does not draw them again. */
export const panelDraws = { count: 0 };

/** The picked box of the Overview in the inspector (owner, 2026-12-24): a folder's or cluster's files, what it
 * uses and what uses it; a file's code first. A file or a name in the code opens here too, with a way back,
 * so reading on never leaves the map. Drawn again only when what it shows changes, not on each hover (NFR-04). */
export const BoxPanel = memo(function BoxPanel(props: {
  ws: string;
  box: { id: string; files: number; symbols: number };
  level: Level;
  confidence: Confidence;
  names: Map<string, string>;
  /** The name of the "." box. */
  root: string;
  onBox: (id: string, level: Level) => void;
  /** Double-click's other way in: the files of a folder or cluster as boxes. */
  onOpen: () => void;
  onClose: () => void;
}) {
  const { ws, box, level } = props;
  panelDraws.count++;
  const [steps, setSteps] = useState<Step[]>([]);
  const go = (s: Step) => setSteps([...steps, s]);
  const onSymbol = (symbol: string) => go({ symbol });
  // What was pressed is gone after a step, so focus goes to the pane's top, which also scrolls there.
  const top = useRef<HTMLElement>(null);
  const depth = useRef(0);
  useEffect(() => {
    if (depth.current !== steps.length) top.current?.focus();
    depth.current = steps.length;
  }, [steps.length]);
  const name = (id: string) => props.names.get(id) ?? (id === "." ? props.root : id);
  const relations = (id: string, of: Level) => (
    <Relations
      key={id}
      ws={ws}
      id={id}
      level={of}
      confidence={props.confidence}
      name={name}
      root={props.root}
      onBox={props.onBox}
    />
  );
  const file = (path: string) => (
    <FileDetails key={path} ws={ws} path={path} onSymbol={onSymbol} relations={relations(path, "file")} />
  );
  const step = steps.at(-1);
  const before = steps.at(-2);
  const backTo = !before ? name(box.id) : "file" in before ? before.file : "the last symbol";
  return (
    <section
      ref={top}
      tabIndex={-1}
      className="cx-box-panel"
      aria-label={`Details of ${name(box.id)}`}
      onKeyDown={(e) => {
        // As on the drawing. Not from a menu over the pane, which closes itself, nor out of a note being written.
        if (e.key !== "Escape" || e.defaultPrevented || !(e.target instanceof HTMLElement)) return;
        if (!e.currentTarget.contains(e.target) || e.target.closest("input, textarea, select")) return;
        e.preventDefault();
        props.onClose();
      }}
    >
      <div className="cx-box-nav">
        {step && (
          <button type="button" className="cx-link" onClick={() => setSteps(steps.slice(0, -1))}>
            ← Back to {backTo}
          </button>
        )}
        <button type="button" className="cx-link cx-box-close" onClick={props.onClose}>
          Close
        </button>
      </div>
      {step && "symbol" in step ? (
        <SymbolInspector ws={ws} id={step.symbol} filters={NO_FILTERS} onSelect={onSymbol} />
      ) : step ? (
        file(step.file)
      ) : level === "file" ? (
        file(box.id)
      ) : (
        <>
          <h2 className="cx-symbol-name">{name(box.id)}</h2>
          <Size ws={ws} box={box} level={level} />
          <div className="cx-place-actions">
            <button type="button" className="cx-button" onClick={props.onOpen}>
              Show its files on the map
            </button>
          </div>
          <FilesIn ws={ws} id={box.id} level={level} onFile={(path) => go({ file: path })} />
          {relations(box.id, level)}
        </>
      )}
    </section>
  );
});
