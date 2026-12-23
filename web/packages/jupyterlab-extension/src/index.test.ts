// @vitest-environment jsdom
/**
 * The plugin against fakes of JupyterLab's pieces it uses: the side panel loads when first shown and
 * follows the active cell, Show in graph opens one graph beside the notebook and moves it after, and a
 * cell with open notes gets a marker that opens its Notes tab.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const posted = new Map<string, unknown[]>();
const frameTitles: string[] = []; // each framed page's own name
const loads = new Map<string, () => void>(); // a framed page's load, fired by the test
vi.mock("@jupyterlab/ui-components", () => {
  class IFrame {
    url = "";
    isVisible = false;
    id = "";
    title = { label: "", icon: undefined as unknown, caption: "" };
    node = document.createElement("div");
    constructor(public options: { sandbox: string[] }) {
      const frame = {
        contentWindow: { postMessage: (m: unknown) => posted.get(this.id || this.url)?.push(m) },
        setAttribute: (name: string, value: string) => {
          if (name === "title") frameTitles.push(value);
        },
        addEventListener: (type: string, f: () => void) => {
          if (type === "load") loads.set(this.id || this.url, f);
        },
      };
      this.node.querySelector = (() => frame) as never;
    }
  }
  class LabIcon {
    constructor(public options: unknown) {}
  }
  return { IFrame, LabIcon };
});
const notify = vi.hoisted(() => ({ warning: vi.fn(), error: vi.fn() }));
vi.mock("@jupyterlab/apputils", () => {
  class MainAreaWidget {
    id = "";
    isDisposed = false;
    title = { label: "", icon: undefined as unknown, closable: false };
    content: { url: string };
    constructor(o: { content: { url: string } }) {
      this.content = o.content;
    }
  }
  return { ICommandPalette: {}, MainAreaWidget, Notification: notify };
});
vi.mock("@jupyterlab/coreutils", () => ({
  PageConfig: { getBaseUrl: () => "/lab-base/" },
  URLExt: { join: (...p: string[]) => p.join("/").replace(/\/+/g, "/") },
}));
vi.mock("@jupyterlab/notebook", () => ({ INotebookTracker: {} }));
const requests: string[] = [];
// What the fake server has indexed: the outline's cells, and how many outline reads fail first.
const server = { cells: ["c1", "c2"], failures: 0, hold: undefined as Promise<void> | undefined };
vi.mock("@jupyterlab/services", () => ({
  ServerConnection: {
    makeRequest: async (url: string, init: RequestInit) => {
      requests.push(`${init.method ?? "GET"} ${url}`);
      if (url.includes("/outline")) await server.hold;
      if (url.includes("/outline") && server.failures > 0) {
        server.failures -= 1;
        return new Response(JSON.stringify({ code: "not_found", detail: "no indexed file n.ipynb" }), { status: 404 });
      }
      const cells = server.cells.map((id) => ({ id: `py:n.ipynb:cell[${id}]`, qualname: `cell[${id}]`, children: [] }));
      const body = url.endsWith("/workspace")
        ? { id: "w1" }
        : url.includes("/outline")
          ? { items: [{ id: "py:n.ipynb:<module>", qualname: "<module>", children: cells }] }
          : { items: [{ anchor_symbol: "py:n.ipynb:cell[c2].f" }], total: 1 };
      return new Response(JSON.stringify(body), { status: 200 });
    },
  },
}));

class Signal<A> {
  private slots: ((s: unknown, a: A) => void)[] = [];
  connect(f: (s: unknown, a: A) => void) {
    this.slots.push(f);
  }
  emit(a: A) {
    for (const f of this.slots) f(this, a);
  }
}
function cell(id: string, type = "code") {
  const promptNode = document.createElement("div");
  return { model: { id, type }, inputArea: { promptNode } };
}
function notebook() {
  const cells = [cell("m", "markdown"), cell("c1"), cell("c2")];
  return {
    id: "nb1",
    isDisposed: false,
    content: { widgets: cells, activeCell: cells[1] },
    context: { path: "n.ipynb", ready: Promise.resolve(), saveState: new Signal<string>() },
  };
}

let resize: () => void = () => {};
beforeEach(() => {
  posted.clear();
  loads.clear();
  frameTitles.length = 0;
  requests.length = 0;
  server.cells = ["c1", "c2"];
  server.failures = 0;
  server.hold = undefined;
  notify.warning.mockClear();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(f: () => void) {
        resize = f;
      }
      observe() {}
    },
  );
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function start() {
  const { default: plugin } = await import("./index.ts");
  const added: { widget: { id: string; url?: string; content?: { url: string } }; area: string; options?: unknown }[] =
    [];
  const commands = new Map<string, { execute: () => unknown; isEnabled?: () => boolean }>();
  const activated: string[] = [];
  const app = {
    serviceManager: { serverSettings: { baseUrl: "/lab-base/" } },
    shell: {
      add: (widget: never, area: string, options?: unknown) => added.push({ widget, area, options }),
      activateById: (id: string) => activated.push(id),
    },
    commands: { addCommand: (id: string, c: never) => commands.set(id, c) },
  };
  const panel = notebook();
  const tracker = {
    currentWidget: panel,
    activeCell: panel.content.activeCell,
    activeCellChanged: new Signal<unknown>(),
    widgetAdded: new Signal<typeof panel>(),
    forEach: (f: (p: typeof panel) => void) => f(panel),
  };
  plugin.activate(app as never, tracker as never, null as never);
  return { added, commands, activated, panel, tracker };
}
const settle = async () => {
  for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r));
};

describe("the JupyterLab extension", () => {
  it("loads its side panel only when shown, then follows the active cell after it rests", async () => {
    const { added, panel, tracker } = await start();
    const side = added.find((a) => a.area === "right")?.widget as { id: string; url: string; isVisible: boolean };
    expect(side.id).toBe("codeithax-side");
    tracker.activeCellChanged.emit(null);
    await vi.advanceTimersByTimeAsync(400);
    expect(side.url).toBe("");
    expect(requests).toEqual([]); // JupyterLab alone never starts the server

    posted.set("codeithax-side", []);
    side.isVisible = true;
    resize();
    expect(side.url).toBe(`/lab-base/codeithax/panel?to=${encodeURIComponent("/explorer?view=split")}`);
    await settle();
    // The first follow waits for the page to load, since a message before it listens is lost.
    expect(posted.get("codeithax-side")).toEqual([]);
    loads.get("codeithax-side")?.();
    await settle();
    expect(posted.get("codeithax-side")).toEqual([{ kind: "follow", ws: "w1", symbol: "py:n.ipynb:cell[c1]" }]);

    panel.content.activeCell = panel.content.widgets[2] as never;
    tracker.activeCellChanged.emit(null);
    tracker.activeCellChanged.emit(null);
    await vi.advanceTimersByTimeAsync(299);
    expect(posted.get("codeithax-side")).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    await settle();
    expect(posted.get("codeithax-side")?.[1]).toEqual({ kind: "follow", ws: "w1", symbol: "py:n.ipynb:cell[c2]" });
  });

  it("opens one graph beside the notebook on Show in graph, and moves it after", async () => {
    const { added, commands, activated, panel } = await start();
    const show = commands.get("codeithax:show-in-graph");
    expect(show?.isEnabled?.()).toBe(true);
    await show?.execute();
    const main = added.find((a) => a.area === "main");
    expect(main?.options).toEqual({ mode: "split-right", ref: "nb1" });
    expect(main?.widget.content?.url).toBe(
      `/lab-base/codeithax/panel?to=${encodeURIComponent("/explorer?symbol=py%3An.ipynb%3Acell%5Bc1%5D&view=split")}`,
    );
    posted.set(main?.widget.content?.url ?? "", []);
    panel.content.activeCell = panel.content.widgets[2] as never;
    await show?.execute();
    expect(added.filter((a) => a.area === "main")).toHaveLength(1);
    expect(posted.get(main?.widget.content?.url ?? "")).toEqual([
      { kind: "show", ws: "w1", to: "/explorer?symbol=py%3An.ipynb%3Acell%5Bc2%5D&view=split" },
    ]);
    expect(activated).toEqual(["codeithax-main", "codeithax-main"]);
    // The side panel's frame and the graph's each have a name of their own (WCAG 4.1.2).
    expect(frameTitles).toEqual(["Code-Ithax side panel", "Code-Ithax graph"]);
  });

  it("marks each code cell with open notes once a view opens, and the marker opens the cell's Notes tab", async () => {
    const { added, commands, tracker, panel } = await start();
    tracker.widgetAdded.emit(panel);
    await settle();
    // Opening a notebook alone asks nothing, so it never starts the server or indexes the folder.
    expect(requests).toEqual([]);
    const [, first, second] = panel.content.widgets;
    expect(second?.inputArea.promptNode.querySelector(".cx-jp-notes")).toBeNull();

    await commands.get("codeithax:open")?.execute();
    await settle();
    expect(first?.inputArea.promptNode.querySelector(".cx-jp-notes")).toBeNull();
    const mark = second?.inputArea.promptNode.querySelector<HTMLButtonElement>(".cx-jp-notes");
    expect(mark?.textContent).toBe("1");
    expect(mark?.getAttribute("aria-label")).toBe("1 open note: show them");
    expect(requests).toContain(`GET /lab-base/codeithax/api/v1/ws/w1/notes?status=open&prefix=n.ipynb`);
    const main = added.find((a) => a.area === "main")?.widget.content?.url ?? "";
    posted.set(main, []);
    mark?.click();
    await settle();
    expect(posted.get(main)).toEqual([
      { kind: "show", ws: "w1", to: "/explorer?symbol=py%3An.ipynb%3Acell%5Bc2%5D&tab=notes" },
    ]);

    // Marked again after a save, once the server has re-indexed it: never twice.
    panel.context.saveState.emit("completed");
    await vi.advanceTimersByTimeAsync(1500);
    await settle();
    expect(second?.inputArea.promptNode.querySelectorAll(".cx-jp-notes")).toHaveLength(1);
  });

  it("reads the outline again when it lacks a cell, so a cell indexed after a save is found", async () => {
    const { added, commands, panel } = await start();
    const added3 = { model: { id: "c3", type: "code" }, inputArea: { promptNode: document.createElement("div") } };
    panel.content.widgets.push(added3 as never);
    panel.content.activeCell = added3 as never;
    const show = commands.get("codeithax:show-in-graph");
    await show?.execute();
    expect(notify.warning).toHaveBeenCalledTimes(1); // not indexed yet: save first
    server.cells = ["c1", "c2", "c3"]; // saved and indexed since
    await show?.execute();
    expect(added.find((a) => a.area === "main")?.widget.content?.url).toBe(
      `/lab-base/codeithax/panel?to=${encodeURIComponent("/explorer?symbol=py%3An.ipynb%3Acell%5Bc3%5D&view=split")}`,
    );
  });

  it("marks again once the folder's first index pass has reached the notebook", async () => {
    const { commands, tracker, panel } = await start();
    tracker.widgetAdded.emit(panel);
    server.failures = 1; // the first pass has not reached the notebook yet
    await commands.get("codeithax:open")?.execute();
    await settle();
    const second = panel.content.widgets[2];
    expect(second?.inputArea.promptNode.querySelector(".cx-jp-notes")).toBeNull();
    await vi.advanceTimersByTimeAsync(2000);
    await settle();
    expect(second?.inputArea.promptNode.querySelector(".cx-jp-notes")?.textContent).toBe("1");
  });

  it("follows a cell the server has not indexed yet once it has, unless the person moves on", async () => {
    const { added, panel, tracker } = await start();
    const side = added.find((a) => a.area === "right")?.widget as unknown as { isVisible: boolean };
    posted.set("codeithax-side", []);
    server.cells = ["c1"]; // the active cell c2 is not indexed yet
    panel.content.activeCell = panel.content.widgets[2] as never;
    side.isVisible = true;
    resize();
    loads.get("codeithax-side")?.();
    await settle();
    expect(posted.get("codeithax-side")).toEqual([]);
    server.cells = ["c1", "c2"];
    await vi.advanceTimersByTimeAsync(2000);
    await settle();
    expect(posted.get("codeithax-side")).toEqual([{ kind: "follow", ws: "w1", symbol: "py:n.ipynb:cell[c2]" }]);

    // Moving to another cell drops the retries of the one before: c3, added and not indexed yet, is
    // never followed once the person is back on c2, even after the server indexes it.
    const c3 = { model: { id: "c3", type: "code" }, inputArea: { promptNode: document.createElement("div") } };
    panel.content.widgets.push(c3 as never);
    panel.content.activeCell = c3 as never;
    tracker.activeCellChanged.emit(null);
    await vi.advanceTimersByTimeAsync(300);
    await settle();
    panel.content.activeCell = panel.content.widgets[2] as never;
    tracker.activeCellChanged.emit(null);
    server.cells = ["c1", "c2", "c3"];
    await vi.advanceTimersByTimeAsync(300);
    await settle();
    await vi.advanceTimersByTimeAsync(6000);
    await settle();
    expect(posted.get("codeithax-side")?.slice(1)).toEqual([
      { kind: "follow", ws: "w1", symbol: "py:n.ipynb:cell[c2]" },
    ]);
  });

  it("marks again a cell missing from the outline once the server has indexed it", async () => {
    const { commands, panel } = await start();
    server.cells = ["c1"];
    await commands.get("codeithax:open")?.execute();
    await settle();
    const second = panel.content.widgets[2];
    expect(second?.inputArea.promptNode.querySelector(".cx-jp-notes")).toBeNull();
    server.cells = ["c1", "c2"];
    await vi.advanceTimersByTimeAsync(2000);
    await settle();
    expect(second?.inputArea.promptNode.querySelector(".cx-jp-notes")?.textContent).toBe("1");
  });

  it("drops a follow whose outline answer comes after the person has moved on", async () => {
    const { added, panel, tracker } = await start();
    const side = added.find((a) => a.area === "right")?.widget as unknown as { isVisible: boolean };
    posted.set("codeithax-side", []);
    let release: () => void = () => {};
    server.hold = new Promise<void>((r) => {
      release = r;
    });
    side.isVisible = true;
    resize();
    loads.get("codeithax-side")?.(); // follows c1, whose outline answer is held
    await settle();
    panel.content.activeCell = panel.content.widgets[2] as never;
    tracker.activeCellChanged.emit(null);
    await vi.advanceTimersByTimeAsync(300); // follows c2, waiting on the same answer
    release();
    await settle();
    expect(posted.get("codeithax-side")).toEqual([{ kind: "follow", ws: "w1", symbol: "py:n.ipynb:cell[c2]" }]);
  });

  it("does not read again or retry for a cell added since the last save", async () => {
    const { commands, tracker, panel } = await start();
    tracker.widgetAdded.emit(panel); // loaded with c1 and c2
    await settle();
    const added3 = { model: { id: "c3", type: "code" }, inputArea: { promptNode: document.createElement("div") } };
    panel.content.widgets.push(added3 as never);
    await commands.get("codeithax:open")?.execute();
    await settle();
    await vi.advanceTimersByTimeAsync(10_000);
    await settle();
    expect(requests.filter((r) => r.includes("/outline"))).toHaveLength(1);
    expect(requests.filter((r) => r.includes("/notes"))).toHaveLength(1);
    expect(panel.content.widgets[2]?.inputArea.promptNode.querySelector(".cx-jp-notes")?.textContent).toBe("1");
  });

  it("does not retry following a cell added since the last save: it waits for the save", async () => {
    const { added, panel, tracker } = await start();
    tracker.widgetAdded.emit(panel); // loaded with c1 and c2
    await settle();
    const side = added.find((a) => a.area === "right")?.widget as unknown as { isVisible: boolean };
    posted.set("codeithax-side", []);
    const c3 = { model: { id: "c3", type: "code" }, inputArea: { promptNode: document.createElement("div") } };
    panel.content.widgets.push(c3 as never);
    panel.content.activeCell = c3 as never;
    side.isVisible = true;
    resize();
    loads.get("codeithax-side")?.();
    await settle();
    expect(vi.getTimerCount()).toBe(0); // no retry is waiting
    requests.length = 0;
    await vi.advanceTimersByTimeAsync(10_000);
    await settle();
    expect(requests.filter((r) => r.includes("/outline"))).toEqual([]);
    expect(posted.get("codeithax-side")).toEqual([]);
  });
});
