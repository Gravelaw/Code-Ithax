import { afterEach, describe, expect, it, vi } from "vitest";
import { openEventStream, type ServerEvent, type SocketLike, type StreamStatus } from "./events.ts";

class FakeSocket implements SocketLike {
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  closed = false;
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.closed = true;
  }
  receive(msg: unknown) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
}

afterEach(() => vi.useRealTimers());

describe("event stream", () => {
  it("says hello, delivers events and resumes from the last seq after a drop", () => {
    vi.useFakeTimers();
    const sockets: FakeSocket[] = [];
    const events: ServerEvent[] = [];
    const statuses: StreamStatus[] = [];
    let resyncs = 0;
    const stream = openEventStream({
      url: "ws://x/api/v1/events",
      connect: () => {
        const s = new FakeSocket();
        sockets.push(s);
        return s;
      },
      onEvent: (e) => events.push(e),
      onResync: () => resyncs++,
      onStatus: (s) => statuses.push(s),
      backoff: [100],
    });
    const first = sockets[0] as FakeSocket;
    first.onopen?.();
    expect(JSON.parse(first.sent[0] ?? "{}")).toEqual({ type: "hello" });
    first.receive({ type: "hello", seq: 7, version: "0.1.0" });
    first.receive({ seq: 8, type: "index.updated", workspace: "w1", data: { paths: ["a.py"] }, at: "t" });
    expect(events).toEqual([{ seq: 8, type: "index.updated", workspace: "w1", data: { paths: ["a.py"] }, at: "t" }]);

    first.onclose?.();
    expect(statuses.at(-1)).toBe("reconnecting");
    vi.advanceTimersByTime(100);
    const second = sockets[1] as FakeSocket;
    second.onopen?.();
    expect(JSON.parse(second.sent[0] ?? "{}")).toEqual({ type: "hello", since: 8 });
    second.receive({ type: "resync", seq: 40 });
    expect(resyncs).toBe(1);
    second.receive({ type: "hello", seq: 40 });
    expect(statuses.at(-1)).toBe("live");

    stream.close();
    expect(second.closed).toBe(true);
    second.onclose?.();
    vi.advanceTimersByTime(1000);
    expect(sockets).toHaveLength(2); // no reconnect after close()
  });

  it("ignores RPC responses and malformed messages", () => {
    const sockets: FakeSocket[] = [];
    const events: ServerEvent[] = [];
    openEventStream({
      url: "ws://x",
      connect: () => {
        const s = new FakeSocket();
        sockets.push(s);
        return s;
      },
      onEvent: (e) => events.push(e),
      onResync: () => {},
    });
    const s = sockets[0] as FakeSocket;
    s.onmessage?.({ data: "not json" });
    s.receive({ type: "response", id: 1, result: {} });
    expect(events).toEqual([]);
  });
});
