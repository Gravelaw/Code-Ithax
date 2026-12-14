import { createApiClient } from "@codeithax/api-client";
import { describe, expect, it } from "vitest";
import { Bridge, PANEL_BASE } from "./bridge.ts";

describe("the panel's bridge", () => {
  it("posts each API request by path and resolves it with the host's answer", async () => {
    const posted: Record<string, unknown>[] = [];
    const bridge = new Bridge((m) => posted.push(m as Record<string, unknown>));
    const api = createApiClient({ baseUrl: PANEL_BASE, fetch: bridge.fetch });
    const got = api.GET("/api/v1/ws");
    await Promise.resolve();
    await new Promise((r) => setTimeout(r, 0));
    expect(posted).toEqual([{ kind: "fetch", id: 1, method: "GET", path: "/api/v1/ws" }]);
    expect(bridge.receive({ kind: "fetch", id: 9, status: 200, contentType: "", body: "" })).toBe(false); // not asked
    bridge.receive({ kind: "fetch", id: 1, status: 200, contentType: "application/json", body: '[{"id":"w1"}]' });
    expect((await got).data).toEqual([{ id: "w1" }]);
  });

  it("sends a body and its type, and turns a problem into the client's error", async () => {
    const posted: Record<string, unknown>[] = [];
    const bridge = new Bridge((m) => posted.push(m as Record<string, unknown>));
    const answer = bridge.fetch(`${PANEL_BASE}/api/v1/ws/w1/notes?x=1`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: '{"body":"hi"}',
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(posted[0]).toEqual({
      kind: "fetch",
      id: 1,
      method: "POST",
      path: "/api/v1/ws/w1/notes?x=1",
      contentType: "application/json",
      body: '{"body":"hi"}',
    });
    bridge.receive({ kind: "fetch", id: 1, status: 204, contentType: "", body: "" });
    expect((await answer).status).toBe(204);
  });

  it("relays an event socket: opening, frames both ways, and either side closing", () => {
    const posted: Record<string, unknown>[] = [];
    const bridge = new Bridge((m) => posted.push(m as Record<string, unknown>));
    const s = bridge.connect("ws://ignored");
    const seen: string[] = [];
    s.onopen = () => s.send('{"type":"hello"}');
    s.onmessage = (ev) => seen.push(ev.data);
    let closed = 0;
    s.onclose = () => closed++;
    expect(posted).toEqual([{ kind: "socket.open", id: 1 }]);
    bridge.receive({ kind: "socket.open", id: 1 });
    bridge.receive({ kind: "socket.message", id: 1, data: '{"type":"job.done"}' });
    expect(posted.at(-1)).toEqual({ kind: "socket.send", id: 1, data: '{"type":"hello"}' });
    expect(seen).toEqual(['{"type":"job.done"}']);
    bridge.receive({ kind: "socket.close", id: 1 });
    expect(closed).toBe(1);
    s.send("late"); // a closed socket sends nothing
    expect(bridge.receive({ kind: "socket.message", id: 1, data: "x" })).toBe(false);
    const t = bridge.connect("ws://ignored");
    t.close();
    expect(posted.slice(-2)).toEqual([
      { kind: "socket.open", id: 2 },
      { kind: "socket.close", id: 2 },
    ]);
  });
});
