/**
 * Code-Ithax in JupyterLab 4 and Notebook 7 (NB-04, NB-05, ADR-65 addendum 2). ui-core's screens run in
 * the page the server extension serves (`/codeithax/panel`), framed here so they share no React or CSS
 * with JupyterLab. This plugin adds:
 * - a side panel whose graph follows the active cell 300 ms after it rests (while its Follow is on);
 * - "Show in graph" on each code cell's toolbar (and in the palette), which opens the graph and code
 *   view on that cell beside the notebook;
 * - a marker on each code cell with open notes, which opens the cell's Notes tab.
 * Its own reads (the workspace, a notebook's outline and notes) go through the same server extension
 * routes as the page, with JupyterLab's own sign-in and XSRF header.
 */
import type { JupyterFrontEnd, JupyterFrontEndPlugin } from "@jupyterlab/application";
import { ICommandPalette, MainAreaWidget, Notification } from "@jupyterlab/apputils";
import { PageConfig, URLExt } from "@jupyterlab/coreutils";
import { INotebookTracker, type NotebookPanel } from "@jupyterlab/notebook";
import { ServerConnection } from "@jupyterlab/services";
import { IFrame, LabIcon } from "@jupyterlab/ui-components";
import { cellSymbol, graphOf, notesLabel, notesPerCell, type OutlineItem, panelUrl } from "./host.ts";

const SANDBOX: IFrame.SandboxExceptions[] = [
  "allow-scripts",
  "allow-same-origin", // the page signs in with Jupyter's cookie and reads JupyterLab's theme
  "allow-forms",
  "allow-downloads", // graph export
  "allow-popups",
];
const FOLLOW_MS = 300;
const NOTES_AFTER_SAVE_MS = 1500; // the server re-indexes a saved notebook before its outline changes
// A notebook not indexed yet (the folder's first pass, or a save the server is still reading): asked
// again this many times, this far apart.
const RETRIES = 3;
const RETRY_MS = 2000;

const graphIcon = new LabIcon({
  name: "codeithax:graph",
  svgstr:
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><g class="jp-icon3" fill="#616161">' +
    '<circle cx="3.5" cy="8" r="2"/><circle cx="12.5" cy="3.5" r="2"/><circle cx="12.5" cy="12.5" r="2"/>' +
    '<path d="M5.3 7.2 10.8 4.3l.5.9-5.5 2.9zM5.3 8.8l5.5 2.9-.5.9-5.5-2.9z"/></g></svg>',
});

type Flat = OutlineItem & { children?: Flat[] };
const flatten = (items: Flat[]): OutlineItem[] => items.flatMap((i) => [i, ...flatten(i.children ?? [])]);

/** `name` is the frame element's own name, which a screen reader says before going in (WCAG 4.1.2). */
function frame(url: string | null, label: string, name: string): IFrame {
  const f = new IFrame({ sandbox: SANDBOX, referrerPolicy: "same-origin" });
  if (url) f.url = url;
  f.title.label = label;
  f.title.icon = graphIcon;
  f.title.caption = "Code-Ithax";
  f.node.querySelector("iframe")?.setAttribute("title", name);
  return f;
}

/** Sends a host message to a framed page, on JupyterLab's own origin only. */
function post(f: IFrame, message: unknown): void {
  f.node.querySelector("iframe")?.contentWindow?.postMessage(message, location.origin);
}

const plugin: JupyterFrontEndPlugin<void> = {
  id: "@codeithax/jupyterlab-extension:plugin",
  description: "Code-Ithax: a graph side panel that follows the active cell, Show in graph, note markers.",
  autoStart: true,
  requires: [INotebookTracker],
  optional: [ICommandPalette],
  activate: (app: JupyterFrontEnd, notebooks: INotebookTracker, palette: ICommandPalette | null) => {
    const settings = app.serviceManager.serverSettings;
    const base = PageConfig.getBaseUrl();
    const url = (...parts: string[]) => URLExt.join(settings.baseUrl, "codeithax", ...parts);

    async function ask<T>(path: string, init: RequestInit = {}): Promise<T> {
      const answer = await ServerConnection.makeRequest(path, init, settings);
      const body = await answer.json().catch(() => ({}));
      if (!answer.ok) throw new Error(body.detail ?? `Code-Ithax answered ${answer.status}.`);
      return body as T;
    }
    // Jupyter's root folder is the workspace, opened (and the server started) on first use only.
    let workspace: Promise<string> | undefined;
    const ws = () => {
      workspace ??= ask<{ id: string }>(url("workspace"), { method: "POST" }).then((w) => w.id);
      workspace.catch(() => {
        workspace = undefined;
      });
      return workspace;
    };
    const wsApi = async (path: string) => url("api", "v1", "ws", encodeURIComponent(await ws()), path);

    // A notebook's outline, read again after each save, and whenever it lacks one of the notebook's code
    // cells (the save may have been read before the server indexed it).
    const outlines = new Map<string, Promise<OutlineItem[]>>();
    const outline = (path: string) => {
      let found = outlines.get(path);
      if (!found) {
        found = wsApi(`outline?path=${encodeURIComponent(path)}`)
          .then((u) => ask<{ items: Flat[] }>(u))
          .then((o) => flatten(o.items));
        found.catch(() => outlines.delete(path));
        outlines.set(path, found);
      }
      return found;
    };
    const codeCells = (panel: NotebookPanel) => panel.content.widgets.filter((c) => c.model.type === "code");
    // Each notebook's code cell IDs as of its last load or save: the cells the server can have indexed.
    // A cell added since has no symbol until the next save, so its absence is no reason to read again.
    const saved = new WeakMap<NotebookPanel, Set<string>>();
    const remember = (panel: NotebookPanel) => saved.set(panel, new Set(codeCells(panel).map((c) => c.model.id)));
    const isSaved = (panel: NotebookPanel, id: string) => saved.get(panel)?.has(id) ?? true;

    /** The notebook's code cells, each with its symbol or undefined (not indexed yet). The outline is
     * read again when a saved cell asked about (`wanted`, else any) is missing, and is not kept then. */
    async function cellSymbols(panel: NotebookPanel, wanted?: number) {
      const path = panel.context.path;
      const cells = codeCells(panel);
      const ids = cells.map((c) => c.model.id);
      const read = async () => {
        const items = await outline(path);
        return cells.map((c, i) => cellSymbol(items, c.model.id, i, ids));
      };
      const lacks = (s: (string | undefined)[], i: number) => !s[i] && isSaved(panel, ids[i] ?? "");
      const missing = (s: (string | undefined)[]) =>
        wanted === undefined ? ids.some((_, i) => lacks(s, i)) : lacks(s, wanted);
      let symbols = await read();
      if (missing(symbols)) {
        outlines.delete(path);
        symbols = await read();
        if (missing(symbols)) outlines.delete(path);
      }
      return { cells, symbols };
    }
    async function symbolOf(panel: NotebookPanel, cell = panel.content.activeCell): Promise<string | undefined> {
      if (cell?.model.type !== "code") return undefined;
      const at = codeCells(panel).indexOf(cell);
      return (await cellSymbols(panel, at)).symbols[at];
    }

    // Code-Ithax is in use once one of its views opens: only then do note markers ask the server, so
    // JupyterLab alone (opening notebooks included) never starts it or indexes the folder.
    let inUse = false;
    const use = () => {
      if (inUse) return;
      inUse = true;
      notebooks.forEach((panel) => {
        marks(panel);
      });
    };

    // The side panel: loaded when first shown.
    const side = frame(null, "", "Code-Ithax side panel");
    side.id = "codeithax-side";
    app.shell.add(side, "right", { rank: 900 });
    let sideLoaded = false;
    const showSide = () => {
      if (!sideLoaded && side.isVisible) {
        sideLoaded = true;
        side.url = panelUrl(base, "/explorer?view=split");
        use();
        // Its first follow waits for the page, which listens once loaded; a message before is lost.
        side.node.querySelector("iframe")?.addEventListener("load", () => void follow(), { once: true });
      }
    };
    new ResizeObserver(showSide).observe(side.node); // a hidden panel has no size; shown, it gets one

    let timer: number | undefined;
    let retry: number | undefined;
    let move = 0; // counts the person's cell changes: a follow started before the latest one gives up
    async function follow(left = RETRIES) {
      const panel = notebooks.currentWidget;
      if (!sideLoaded || !side.isVisible || !panel) return;
      const started = move;
      const cell = panel.content.activeCell;
      const symbol = await symbolOf(panel, cell).catch(() => undefined);
      if (started !== move) return;
      if (symbol) post(side, { kind: "follow", ws: await ws(), symbol });
      else if (left > 0 && cell?.model.type === "code" && isSaved(panel, cell.model.id)) {
        retry = window.setTimeout(() => void follow(left - 1), RETRY_MS); // not indexed yet: ask again
      }
    }
    const followSoon = () => {
      move += 1;
      window.clearTimeout(timer);
      window.clearTimeout(retry);
      timer = window.setTimeout(() => void follow(), FOLLOW_MS);
    };
    notebooks.activeCellChanged.connect(followSoon);

    // The main-area graph: one, reused and moved by Show in graph.
    let main: MainAreaWidget<IFrame> | undefined;
    async function open(to: string, beside?: NotebookPanel) {
      use();
      if (main && !main.isDisposed) {
        post(main.content, { kind: "show", ws: await ws(), to });
        app.shell.activateById(main.id);
        return;
      }
      main = new MainAreaWidget({ content: frame(panelUrl(base, to), "Code-Ithax", "Code-Ithax graph") });
      main.id = "codeithax-main";
      main.title.label = "Code-Ithax";
      main.title.icon = graphIcon;
      main.title.closable = true;
      app.shell.add(main, "main", beside ? { mode: "split-right", ref: beside.id } : undefined);
      app.shell.activateById(main.id);
    }

    app.commands.addCommand("codeithax:show-in-graph", {
      label: "Show in graph",
      caption: "Code-Ithax: the graph and code view on this cell",
      icon: graphIcon,
      isEnabled: () => notebooks.activeCell?.model.type === "code",
      execute: async () => {
        const panel = notebooks.currentWidget;
        if (!panel) return;
        try {
          const symbol = await symbolOf(panel);
          if (symbol) await open(graphOf(symbol), panel);
          else Notification.warning("Code-Ithax has not indexed this cell yet. Save the notebook, then try again.");
        } catch (e) {
          Notification.error(`Code-Ithax: ${(e as Error).message}`);
        }
      },
    });
    app.commands.addCommand("codeithax:open", {
      label: "Open Code-Ithax",
      caption: "Code-Ithax's graph and code view on Jupyter's folder",
      icon: graphIcon,
      execute: () => open("/explorer?view=split"),
    });
    palette?.addItem({ command: "codeithax:open", category: "Code-Ithax" });
    palette?.addItem({ command: "codeithax:show-in-graph", category: "Code-Ithax" });

    // Note markers: each code cell with open notes, once Code-Ithax is in use, when a notebook opens and
    // after each save.
    /** Marks the notebook's cells; false when some code cell is not indexed yet. */
    async function mark(panel: NotebookPanel): Promise<boolean> {
      if (!inUse) return true;
      const path = panel.context.path;
      const notes = await ask<{ items: { anchor_symbol: string | null }[] }>(
        await wsApi(`notes?status=open&prefix=${encodeURIComponent(path)}`),
      );
      const per = notesPerCell(notes.items);
      const { cells, symbols } = await cellSymbols(panel);
      cells.forEach((cell, i) => {
        const prompt = cell.inputArea?.promptNode;
        prompt?.querySelector(".cx-jp-notes")?.remove();
        const symbol = symbols[i];
        const n = symbol ? (per.get(symbol) ?? 0) : 0;
        if (!prompt || !symbol || n === 0) return;
        const button = document.createElement("button");
        button.className = "cx-jp-notes";
        button.textContent = String(n);
        button.title = button.ariaLabel = `${notesLabel(n)}: show them`;
        button.addEventListener("click", (e) => {
          e.stopPropagation();
          void open(`/explorer?symbol=${encodeURIComponent(symbol)}&tab=notes`, panel);
        });
        prompt.append(button);
      });
      return cells.every((c, i) => symbols[i] || !isSaved(panel, c.model.id)); // unsaved cells wait for a save
    }
    const marks = (panel: NotebookPanel, left = RETRIES) => {
      const again = () => {
        if (left > 0 && !panel.isDisposed) window.setTimeout(() => marks(panel, left - 1), RETRY_MS);
      };
      void mark(panel).then((done) => (done ? undefined : again()), again);
    };
    notebooks.widgetAdded.connect((_, panel) => {
      void panel.context.ready.then(() => {
        remember(panel);
        marks(panel);
      });
      panel.context.saveState.connect((_, state) => {
        if (state !== "completed") return;
        remember(panel);
        outlines.delete(panel.context.path);
        window.setTimeout(() => marks(panel), NOTES_AFTER_SAVE_MS);
      });
    });
  },
};

export default plugin;
