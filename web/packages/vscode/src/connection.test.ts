import { writeFileSync } from "node:fs";
import { mkdtemp, rm, stat, utimes, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ConnectError, Connection, proofFor } from "./connection.ts";

let dir: string;
let file: string;
beforeEach(async () => {
  dir = await mkdtemp(join(tmpdir(), "cix-"));
  file = join(dir, "server.json");
});

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

/** A fake server on port 5123 with token "tok": /prove, /hello, and POST /ws that opens a folder. `prove`
 * is how it answers `/prove`: with the token's proof, a wrong one (another program), or 404 (an older server). */
function fakeServer(apiVersion = "1.0", jobStates: string[] = [], prove: "ok" | "wrong" | "old" | "foreign" = "ok") {
  const seen: Request[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL) => {
    const request = input as Request;
    seen.push(request);
    const url = new URL(request.url);
    if (url.host !== "127.0.0.1:5123") throw new TypeError("fetch failed");
    if (url.pathname === "/api/v1/prove") {
      if (prove === "old") return json({ status: 401, code: "unauthorized" }, 401);
      if (prove === "foreign") return json({ error: "nope" }, 404);
      const challenge = url.searchParams.get("challenge") ?? "";
      return json({ proof: proofFor(prove === "ok" ? "tok" : "other", challenge) });
    }
    // Another program that took the port answers 401 too, but not with Code-Ithax's problem code.
    if (prove === "foreign") return json({ error: "login required" }, 401);
    if (request.headers.get("Authorization") !== "Bearer tok") return json({ status: 401, code: "unauthorized" }, 401);
    if (url.pathname === "/api/v1/hello") return json({ version: "0.9", api_version: apiVersion });
    if (url.pathname === "/api/v1/ws" && request.method === "POST") {
      const { root } = (await request.json()) as { root: string };
      return json({ id: `ws-${root}`, name: "p", root, trusted: false, watch: "on", counts: {} });
    }
    if (url.pathname.endsWith("/index") && request.method === "POST") return json({ job_id: "j1" });
    if (url.pathname.endsWith("/jobs/j1")) return json({ state: jobStates.shift() ?? "done" });
    return json({ status: 404 }, 404);
  });
  return { fetch: fetch as unknown as typeof globalThis.fetch, seen };
}

const running = () => writeFile(file, JSON.stringify({ pid: 1, port: 5123, token: "tok", version: "0.9" }));

describe("Connection", () => {
  it("uses the running server with its token, and opens each folder once", async () => {
    await running();
    const { fetch, seen } = fakeServer();
    const start = vi.fn();
    const c = new Connection({ discoveryFile: file, startCommand: () => ["codeithax"], start, fetch });
    const server = await c.connect();
    expect([server.port, server.version, server.apiVersion]).toEqual([5123, "0.9", "1.0"]);
    expect(await Promise.all([c.workspace("/p"), c.workspace("/p")])).toEqual(["ws-/p", "ws-/p"]);
    expect(seen.filter((r) => r.method === "POST").map((r) => new URL(r.url).pathname)).toEqual([
      "/api/v1/ws",
      "/api/v1/ws/ws-%2Fp/index",
    ]);
    expect(start).not.toHaveBeenCalled();
  });

  it("indexes a folder it opens and says when the pass has ended", async () => {
    await running();
    const { fetch, seen } = fakeServer("1.0", ["queued", "running", "running"]);
    const indexed: string[] = [];
    const sleep = vi.fn(async () => {});
    const c = new Connection({
      discoveryFile: file,
      startCommand: () => null,
      start: vi.fn(),
      fetch,
      sleep,
      onIndexed: (root) => indexed.push(root),
    });
    expect(await c.workspace("/p")).toBe("ws-/p");
    await vi.waitFor(() => expect(indexed).toEqual(["/p"]));
    expect(seen.filter((r) => r.url.endsWith("/jobs/j1"))).toHaveLength(4); // queued, running, running, done
  });

  it("starts a headless server when none answers, and waits for its discovery file", async () => {
    const { fetch } = fakeServer();
    const start = vi.fn(async () => {});
    const sleep = vi.fn(async () => {
      if (sleep.mock.calls.length === 3) await running();
    });
    const c = new Connection({ discoveryFile: file, startCommand: () => ["uvx", "codeithax"], start, fetch, sleep });
    expect((await c.connect()).port).toBe(5123);
    expect(start).toHaveBeenCalledWith("uvx", ["codeithax", "serve", "--headless", "--quiet"]);
  });

  it("starts one server when two windows find none at once", async () => {
    const { fetch } = fakeServer();
    const start = vi.fn(async () => {});
    let ticks = 0;
    const sleep = async () => {
      if (++ticks === 6) await running(); // the started server writes its file a little later
    };
    const opts = { discoveryFile: file, startCommand: () => ["codeithax"], start, fetch, sleep };
    const [a, b] = await Promise.all([new Connection(opts).connect(), new Connection(opts).connect()]);
    expect([a.port, b.port]).toEqual([5123, 5123]);
    expect(start).toHaveBeenCalledTimes(1);
    await expect(stat(join(dir, "server.start.lock"))).rejects.toThrow(); // removed once it answered
  });

  it("takes over a start lock its starter left behind", async () => {
    await writeFile(join(dir, "server.start.lock"), "1");
    const old = new Date(Date.now() - 60_000);
    await utimes(join(dir, "server.start.lock"), old, old);
    const { fetch } = fakeServer();
    const start = vi.fn(async () => {
      await running();
    });
    const c = new Connection({
      discoveryFile: file,
      startCommand: () => ["codeithax"],
      start,
      fetch,
      sleep: async () => {},
    });
    expect((await c.connect()).port).toBe(5123);
    expect(start).toHaveBeenCalledTimes(1);
  });

  it("lets one of two windows take over a stale lock", async () => {
    await writeFile(join(dir, "server.start.lock"), "1");
    const old = new Date(Date.now() - 60_000);
    await utimes(join(dir, "server.start.lock"), old, old);
    const { fetch } = fakeServer();
    // The server comes up only if started, and some 50 ms (five real 10 ms waits) later, well after
    // the other window's lock calls are done: two windows that both took the lock would both start,
    // and a window that took it late (after the other's start and release) finds the server on its
    // second look and starts none.
    let ticks = -1;
    const start = vi.fn(async () => {
      if (ticks < 0) ticks = 0;
    });
    const sleep = async () => {
      await new Promise((resolve) => setTimeout(resolve, 10));
      if (ticks >= 0 && ++ticks === 5) await running();
    };
    const opts = { discoveryFile: file, startCommand: () => ["codeithax"], start, fetch, sleep };
    await Promise.all([new Connection(opts).connect(), new Connection(opts).connect()]);
    expect(start).toHaveBeenCalledTimes(1);
  });

  it("does not start a server that another window started after the first look", async () => {
    const { fetch } = fakeServer();
    const start = vi.fn(async () => {});
    // The other window starts its server and gives the lock up between this one's probe and lock.
    const startCommand = () => {
      writeFileSync(file, JSON.stringify({ pid: 1, port: 5123, token: "tok", version: "0.9" }));
      return ["codeithax"];
    };
    const c = new Connection({ discoveryFile: file, startCommand, start, fetch, alive: () => false });
    expect((await c.connect()).port).toBe(5123);
    expect(start).not.toHaveBeenCalled();
  });

  it("ignores a discovery file left by a server that is gone", async () => {
    await writeFile(file, JSON.stringify({ pid: 1, port: 4999, token: "tok", version: "0.9" }));
    const { fetch } = fakeServer();
    const alive = vi.fn(() => false);
    const c = new Connection({ discoveryFile: file, startCommand: () => null, start: vi.fn(), fetch, alive });
    await expect(c.connect()).rejects.toThrow("No Code-Ithax server is running");
    expect(alive).toHaveBeenCalledWith(1); // its process is gone too: not waited for
  });

  it("gives a live server that answered slowly more time instead of starting another", async () => {
    await running();
    const { fetch } = fakeServer();
    let hellos = 0;
    const slowFirst = (async (input: Request) => {
      if (input.url.endsWith("/hello") && hellos++ === 0) throw new DOMException("timed out", "TimeoutError");
      return fetch(input);
    }) as typeof globalThis.fetch;
    const start = vi.fn();
    const alive = vi.fn(() => true);
    const c = new Connection({
      discoveryFile: file,
      startCommand: () => ["codeithax"],
      start,
      fetch: slowFirst,
      alive,
    });
    expect((await c.connect()).port).toBe(5123);
    expect(alive).toHaveBeenCalledWith(1);
    expect(start).not.toHaveBeenCalled();
  });

  it("sends the token only to a server that proves it holds it", async () => {
    await running();
    const { fetch, seen } = fakeServer();
    const c = new Connection({ discoveryFile: file, startCommand: () => null, start: vi.fn(), fetch });
    expect((await c.connect()).port).toBe(5123);
    const [first, second] = seen;
    expect(new URL(first?.url ?? "").pathname).toBe("/api/v1/prove");
    expect(first?.headers.get("Authorization")).toBeNull();
    const challenge = new URL(first?.url ?? "").searchParams.get("challenge") ?? "";
    expect(challenge).toMatch(/^[A-Za-z0-9_-]{16,128}$/);
    expect(new URL(second?.url ?? "").pathname).toBe("/api/v1/hello");
    // A fresh challenge each time.
    c.reset();
    await c.connect();
    const again = seen.filter((r) => r.url.includes("/prove")).map((r) => new URL(r.url).searchParams.get("challenge"));
    expect(new Set(again).size).toBe(2);
  });

  it("never sends the token to a program that cannot prove it holds it", async () => {
    await running();
    const { fetch, seen } = fakeServer("1.0", [], "wrong");
    const alive = vi.fn(() => false);
    const c = new Connection({ discoveryFile: file, startCommand: () => null, start: vi.fn(), fetch, alive });
    await expect(c.connect()).rejects.toThrow("No Code-Ithax server is running");
    expect(seen.length).toBeGreaterThan(0);
    expect(seen.every((r) => r.headers.get("Authorization") === null)).toBe(true);
  });

  it("says when an older server holds the port instead of starting another beside it", async () => {
    await running();
    const { fetch, seen } = fakeServer("1.0", [], "old");
    const start = vi.fn();
    const c = new Connection({
      discoveryFile: file,
      startCommand: () => ["codeithax"],
      start,
      fetch,
      alive: () => true,
    });
    await expect(c.connect()).rejects.toThrow(
      "A Code-Ithax server of an older version is running (process 1, port 5123). Stop it, then reconnect.",
    );
    expect(start).not.toHaveBeenCalled();
    expect(seen.every((r) => r.headers.get("Authorization") === null)).toBe(true);
  });

  it("starts a server when another program holds a live process's port", async () => {
    await running();
    const { fetch, seen } = fakeServer("1.0", [], "foreign");
    const start = vi.fn(async () => {
      throw new Error("spawn codeithax ENOENT");
    });
    const c = new Connection({
      discoveryFile: file,
      startCommand: () => ["codeithax"],
      start,
      fetch,
      alive: () => true,
      startTimeoutMs: 0,
    });
    await expect(c.connect()).rejects.toThrow(/Could not start the Code-Ithax server/);
    expect(start).toHaveBeenCalled();
    expect(seen.some((r) => new URL(r.url).pathname === "/api/v1/hello")).toBe(true);
    expect(seen.every((r) => r.headers.get("Authorization") === null)).toBe(true);
  });

  it("refuses a server of another API version", async () => {
    await running();
    const { fetch } = fakeServer("2.0");
    const c = new Connection({ discoveryFile: file, startCommand: () => null, start: vi.fn(), fetch });
    await expect(c.connect()).rejects.toThrow(/speaks API 2\.0, and this extension needs 1\.x/);
  });

  it("says how to fix a program that cannot start, and tries afresh next time", async () => {
    const { fetch } = fakeServer();
    const start = vi.fn(async () => {
      throw new Error("spawn codeithax ENOENT");
    });
    const c = new Connection({ discoveryFile: file, startCommand: () => ["codeithax"], start, fetch });
    const failed = c.connect();
    await expect(failed).rejects.toBeInstanceOf(ConnectError);
    await expect(failed).rejects.toThrow(/set codeithax.server.command in your user settings/);
    await running();
    expect((await c.connect()).port).toBe(5123);
  });

  it("gives up when a started server never writes its file", async () => {
    const { fetch } = fakeServer();
    const c = new Connection({
      discoveryFile: file,
      startCommand: () => ["codeithax"],
      start: async () => {},
      fetch,
      sleep: async () => {},
      startTimeoutMs: 5,
    });
    await expect(c.connect()).rejects.toThrow("did not start in time");
    await rm(dir, { recursive: true });
  });
});
