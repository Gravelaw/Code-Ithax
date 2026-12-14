import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Server } from "./connection.ts";
import { Panels, panelHtml } from "./panel.ts";
import { type FakePanel, fake, Uri } from "./testing/vscode.ts";

const at = { ws: "w1", to: "/explorer" };

function server(answer: () => Promise<Response>, opened: unknown[] = []): Server {
  return {
    request: () => answer(),
    openEvents: () => {
      const s = { onopen: null, onmessage: null, onclose: null, send() {}, close() {} };
      opened.push(s);
      return s;
    },
  } as unknown as Server;
}

beforeEach(() => fake.reset());

describe("the panel host", () => {
  it("forgets the connection when the server refuses the token or does not answer", async () => {
    const stale = vi.fn();
    let answer = async () => new Response("{}", { status: 401 });
    const panels = new Panels(Uri.file("/ext") as never, async () => server(() => answer()), stale);
    panels.show(at);
    const panel = fake.panels[0] as FakePanel;
    panel.post({ kind: "ready" });
    panel.post({ kind: "fetch", id: 1, method: "GET", path: "/api/v1/ws" });
    await vi.waitFor(() => expect(panel.posted).toHaveLength(1));
    expect(stale).toHaveBeenCalledTimes(1);
    answer = async () => {
      throw new TypeError("fetch failed");
    };
    panel.post({ kind: "fetch", id: 2, method: "GET", path: "/api/v1/ws" });
    await vi.waitFor(() => expect(panel.posted).toHaveLength(2));
    expect([(panel.posted[1] as { status: number }).status, stale.mock.calls.length]).toEqual([502, 2]);
    answer = async () => new Response("[]", { status: 200 });
    panel.post({ kind: "fetch", id: 3, method: "GET", path: "/api/v1/ws" });
    await vi.waitFor(() => expect(panel.posted).toHaveLength(3));
    expect(stale).toHaveBeenCalledTimes(2);
  });

  it("opens no server socket the webview closed while the server was being reached", async () => {
    let reach: (s: Server) => void = () => undefined;
    const opened: unknown[] = [];
    const panels = new Panels(Uri.file("/ext") as never, () => new Promise<Server>((r) => (reach = r)));
    panels.show(at);
    const panel = fake.panels[0] as FakePanel;
    panel.post({ kind: "ready" });
    panel.post({ kind: "socket.open", id: 4 });
    panel.post({ kind: "socket.close", id: 4 });
    reach(server(async () => new Response(""), opened));
    await new Promise((r) => setTimeout(r, 0));
    expect(opened).toEqual([]);
    expect(panel.posted).toEqual([]);
  });

  it("sends nothing to a panel opened after the one that asked was closed", async () => {
    let reach: (s: Server) => void = () => undefined;
    const opened: unknown[] = [];
    const panels = new Panels(Uri.file("/ext") as never, () => new Promise<Server>((r) => (reach = r)));
    panels.show(at);
    const first = fake.panels[0] as FakePanel;
    first.post({ kind: "ready" });
    first.post({ kind: "socket.open", id: 1 });
    first.post({ kind: "fetch", id: 2, method: "GET", path: "/api/v1/ws" });
    first.dispose();
    panels.show(at);
    const second = fake.panels[1] as FakePanel;
    second.post({ kind: "ready" });
    reach(server(async () => new Response("[]"), opened));
    await new Promise((r) => setTimeout(r, 10));
    expect(opened).toEqual([]);
    expect([first.posted, second.posted]).toEqual([[], []]);
  });

  it("keeps a new panel's early close when an old panel's socket with the same id is still opening", async () => {
    const reaches: ((s: Server) => void)[] = [];
    const opened: unknown[] = [];
    const panels = new Panels(Uri.file("/ext") as never, () => new Promise<Server>((r) => reaches.push(r)));
    panels.show(at);
    const first = fake.panels[0] as FakePanel;
    first.post({ kind: "ready" });
    first.post({ kind: "socket.open", id: 1 });
    first.dispose();
    panels.show(at);
    const second = fake.panels[1] as FakePanel;
    second.post({ kind: "ready" });
    second.post({ kind: "socket.open", id: 1 });
    second.post({ kind: "socket.close", id: 1 });
    const s = server(async () => new Response(""), opened);
    for (const reach of reaches) reach(s);
    await new Promise((r) => setTimeout(r, 0));
    expect(opened).toEqual([]);
  });

  it("escapes the workspace and screen it writes into the page", () => {
    const html = panelHtml({
      script: "s.js",
      style: "s.css",
      cspSource: "src",
      nonce: "n",
      at: { ws: 'w"1', to: '/explorer?symbol=a"><script>&' },
    });
    expect(html).toContain('data-ws="w&quot;1" data-to="/explorer?symbol=a&quot;>&lt;script>&amp;"');
    expect(html.match(/<script/g)).toHaveLength(1);
  });
});
