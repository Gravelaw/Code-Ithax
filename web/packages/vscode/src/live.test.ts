import { describe, expect, it, vi } from "vitest";
import { type EventSocket, listen } from "./live.ts";

const socket = () => {
  const s: EventSocket & { sent: string[]; closed: number } = {
    onopen: null,
    onmessage: null,
    onclose: null,
    sent: [],
    closed: 0,
    send(data) {
      s.sent.push(data);
    },
    close() {
      s.closed++;
    },
  };
  return s;
};

describe("listen", () => {
  it("says hello, passes each event's type on, and skips what is not an event", async () => {
    const s = socket();
    const seen: string[] = [];
    const l = listen(
      async () => s,
      (t) => seen.push(t),
    );
    await vi.waitFor(() => expect(s.onopen).not.toBeNull());
    s.onopen?.();
    expect(s.sent).toEqual(['{"type":"hello"}']);
    for (const data of ['{"type":"hello","version":"1"}', '{"type":"note.updated","seq":3}', "not json", '{"seq":4}'])
      s.onmessage?.({ data });
    expect(seen).toEqual(["hello", "note.updated"]);
    l.dispose();
    expect(s.closed).toBe(1);
  });

  it("waits while there is no server, and opens a closed socket again", async () => {
    vi.useFakeTimers();
    try {
      const sockets = [socket(), socket()];
      let ready = false;
      const open = vi.fn(async () => (ready ? (sockets.shift() ?? null) : null));
      const l = listen(open, () => {}, 1000);
      await vi.advanceTimersByTimeAsync(0);
      expect(open).toHaveBeenCalledTimes(1);
      ready = true;
      await vi.advanceTimersByTimeAsync(1000);
      expect([open.mock.calls.length, sockets.length]).toEqual([2, 1]);
      await vi.advanceTimersByTimeAsync(5000);
      expect(open).toHaveBeenCalledTimes(2); // an open socket is not opened again
      const second = sockets[0];
      void (open.mock.results[1]?.value as Promise<EventSocket> | undefined)?.then((s) => s.onclose?.());
      await vi.advanceTimersByTimeAsync(1000);
      expect([open.mock.calls.length, sockets.length]).toEqual([3, 0]);
      l.dispose();
      await vi.advanceTimersByTimeAsync(5000);
      expect(open).toHaveBeenCalledTimes(3);
      expect(second?.closed).toBe(1); // disposing closes the open socket
    } finally {
      vi.useRealTimers();
    }
  });
});
