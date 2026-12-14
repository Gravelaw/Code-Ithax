// @vitest-environment jsdom
/**
 * The plugin against fakes of JupyterLab's pieces it uses: the side panel loads when first shown and
 * follows the active cell, Show in graph opens one graph beside the notebook and moves it after, and a
 * cell with open notes gets a marker that opens its Notes tab.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const posted = new Map<string, unknown[]>();
vi.mock("@jupyterlab/ui-components", () => {
  class IFrame {
    url = "";
    isVisible = false;
    id = "";
    title = { label: "", icon: undefined as unknown, caption: "" };
    node = document.createElement("div");
    constructor(public options: { sandbox: string[] }) {
      const frame = { contentWindow: { postMessage: (m: unknown) => posted.get(this.id || this.url)?.push(m) } };
      this.node.querySelector = (() => frame) as never;
    }
  }
  class LabIcon {
    constructor(public options: unknown) {}
  }
  return { IFrame, LabIcon };
});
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
  return { ICommandPalette: {}, MainAreaWidget, Notification: { warning: vi.fn(), error: vi.fn() } };
});
vi.mock("@jupyterlab/coreutils", () => ({
  PageConfig: { getBaseUrl: () => "/lab-base/" },
  URLExt: { join: (...p: string[]) => p.join("/").replace(/\/+/g, "/") },
}));
vi.mock("@jupyterlab/notebook", () => ({ INotebookTracker: {} }));
const requests: string[] = [];
vi.mock("@jupyterlab/services", () => ({
  ServerConnection: {
    makeRequest: async (url: string, init: RequestInit) => {
      requests.push(`${init.method ?? "GET"} ${url}`);
      const body = url.endsWith("/workspace")
        ? { id: "w1" }
        : url.includes("/outline")
          ? {
              items: [
                {
                  id: "py:n.ipynb:<module>",
                  qualname: "<module>",
                  children: [
                    { id: "py:n.ipynb:cell[c1]", qualname: "cell[c1]", children: [] },
                    { id: "py:n.ipynb:cell[c2]", qualname: "cell[c2]" },
                  ],
                },
              ],
            }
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
    content: { widgets: cells, activeCell: cells[1] },
    context: { path: "n.ipynb", ready: Promise.resolve(), saveState: new Signal<string>() },
  };
}

let resize: () => void = () => {};
beforeEach(() => {
  posted.clear();
  requests.length = 0;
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
});
