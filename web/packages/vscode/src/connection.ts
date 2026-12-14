import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { dirname, join } from "node:path";
import { type ApiClient, createApiClient } from "@codeithax/api-client";
import { type Discovery, readDiscovery } from "./discovery.ts";
import type { EventSocket } from "./live.ts";
import { releaseLock, takeLock } from "./lock.ts";
import { checkApiVersion } from "./version.ts";

/** Starts a program, resolving once it started and rejecting when it could not (not found, say). */
export type Starter = (command: string, args: string[]) => Promise<void>;

export type ConnectionOptions = {
  discoveryFile: string;
  /** The program and first arguments that start a server, or null to never start one (read when needed). */
  startCommand: () => string[] | null;
  start: Starter;
  fetch?: typeof fetch;
  sleep?: (ms: number) => Promise<void>;
  /** How long a started server has to write its discovery file. */
  startTimeoutMs?: number;
  /** Whether a process is alive (default: signal 0); a live server that answered slowly is not replaced. */
  alive?: (pid: number) => boolean;
  /** Called when the index pass started for a folder has ended, so views can ask again. */
  onIndexed?: (root: string) => void;
};

export type Server = {
  port: number;
  version: string;
  apiVersion: string;
  client: ApiClient;
  /** The URL that opens a page of the browser app, signed in (`/launch`, which drops the token). */
  pageUrl: (next: string) => string;
  /** A socket to the server's events (`/api/v1/events`), signed in with the token. */
  openEvents: () => EventSocket;
  /** An API request (a path under `/api/v1/` with its query), signed in with the token: an editor
   * panel's requests go through it (VSC-06, `proxy.ts`). */
  request: (path: string, init: RequestInit) => Promise<Response>;
};

/** A failure to reach a usable server, with a message for the user. */
export class ConnectError extends Error {
  override name = "ConnectError";
}

const HEADLESS = ["serve", "--headless", "--quiet"];

function isAlive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch (e) {
    return (e as NodeJS.ErrnoException).code === "EPERM"; // alive, owned by someone else
  }
}

/**
 * The extension's link to the local server (VSC-01): the server named by the discovery file, or one
 * it starts headless; its API version checked; workspace folders opened on it once each.
 */
export class Connection {
  private server: Promise<Server> | null = null;
  private readonly folders = new Map<string, Promise<string>>();
  private readonly fetch: typeof fetch;
  private readonly sleep: (ms: number) => Promise<void>;

  constructor(private readonly opts: ConnectionOptions) {
    this.fetch = opts.fetch ?? globalThis.fetch;
    this.sleep = opts.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
  }

  /** The server, connecting (and starting it) on first use; a failed attempt is tried afresh next time. */
  connect(): Promise<Server> {
    if (this.server === null) {
      this.server = this.attach();
      this.server.catch(() => this.reset());
    }
    return this.server;
  }

  /** The server when one is connected or being connected to; never starts one. */
  connected(): Promise<Server> | null {
    return this.server;
  }

  /** Forgets the server and the opened folders, after it went away or the user asked to reconnect. */
  reset(): void {
    this.server = null;
    this.folders.clear();
  }

  /**
   * The workspace id of a folder, opening it on the server the first time and starting an index pass
   * there (opening only watches; a pass reads only files that changed since the last one).
   */
  workspace(root: string): Promise<string> {
    let id = this.folders.get(root);
    if (id === undefined) {
      id = this.connect().then(async ({ client }) => {
        const { data } = await client.POST("/api/v1/ws", { body: { root } });
        if (!data) throw new ConnectError(`The server did not open ${root}.`);
        const job = (await client.POST("/api/v1/ws/{ws}/index", { params: { path: { ws: data.id } } })).data;
        if (typeof job?.job_id === "string") void this.whenDone(client, data.id, job.job_id, root);
        return data.id;
      });
      id.catch(() => this.folders.delete(root));
      this.folders.set(root, id);
    }
    return id;
  }

  /** Waits for a job to end, polling once a second; its final state (`done`, `failed`, `cancelled`). */
  async waitForJob(client: ApiClient, ws: string, jobId: string): Promise<string> {
    for (;;) {
      const job = await client.GET("/api/v1/ws/{ws}/jobs/{job_id}", { params: { path: { ws, job_id: jobId } } });
      const state = job.data?.state;
      if (state !== "queued" && state !== "running") return String(state);
      await this.sleep(1000);
    }
  }

  /** Tells `onIndexed` when a folder's index pass has ended. */
  private async whenDone(client: ApiClient, ws: string, jobId: string, root: string): Promise<void> {
    try {
      await this.waitForJob(client, ws, jobId);
    } catch {
      return; // the server went away: the next request reconnects and indexes again
    }
    this.opts.onIndexed?.(root);
  }

  private async attach(): Promise<Server> {
    const found = await this.probe(2000);
    if (found) return found;
    // A busy server can miss 2 s; while the process the file names lives, give it longer before
    // starting another one, which would leave it running with nothing pointing at it.
    const info = await readDiscovery(this.opts.discoveryFile);
    if (info !== null && info.pid > 0 && (this.opts.alive ?? isAlive)(info.pid)) {
      const slow = await this.probe(10_000);
      if (slow) return slow;
      // A live server from before `/prove` cannot prove itself: starting another beside it would leave
      // two servers holding workspace locks, so say so instead (as the CLI does).
      if (await this.olderServer(info)) {
        throw new ConnectError(
          `A Code-Ithax server of an older version is running (process ${info.pid}, port ${info.port}). ` +
            "Stop it, then reconnect.",
        );
      }
    }
    const command = this.opts.startCommand();
    if (command === null || command.length === 0 || !command[0]) {
      throw new ConnectError("No Code-Ithax server is running. Start one with: codeithax serve");
    }
    const [program, ...first] = command as [string, ...string[]];
    const timeout = this.opts.startTimeoutMs ?? 20_000;
    // Windows restored together each find no server: only the one that takes the lock starts one,
    // and the others wait for its discovery file.
    const lock = join(dirname(this.opts.discoveryFile), "server.start.lock");
    const held = await takeLock(lock, timeout + 5000);
    const mine = held !== null;
    try {
      if (mine) {
        // Another window may have started a server and given the lock up after this one's probe.
        const late = await this.probe(2000);
        if (late) return late;
        try {
          await this.opts.start(program, [...first, ...HEADLESS]);
        } catch (e) {
          throw new ConnectError(
            `Could not start the Code-Ithax server with ${program} (${(e as Error).message}). ` +
              "Install codeithax, or set codeithax.server.command in your user settings.",
          );
        }
      }
      const deadline = Date.now() + timeout;
      while (Date.now() < deadline) {
        await this.sleep(250);
        const started = await this.probe(2000);
        if (started) return started;
      }
      throw new ConnectError("The Code-Ithax server did not start in time (see ~/.codeithax/logs).");
    } finally {
      if (held) await releaseLock(lock, held);
    }
  }

  /** The server the discovery file names when it answers with its token; its API version checked. */
  private async probe(timeoutMs: number): Promise<Server | null> {
    const info = await readDiscovery(this.opts.discoveryFile);
    if (info === null) return null;
    // The server proves it holds the token before the token is sent, so a program that took a dead
    // server's port never sees it (security review 2026-12).
    if (!(await this.proves(info, timeoutMs))) return null;
    const client = this.client(info);
    let hello: Record<string, unknown> | undefined;
    try {
      hello = (await client.GET("/api/v1/hello", { signal: AbortSignal.timeout(timeoutMs) })).data;
    } catch {
      return null; // a file left by a server that is gone, or another program on its port
    }
    if (!hello) return null;
    const refused = checkApiVersion(hello.api_version, hello.version);
    if (refused !== null) throw new ConnectError(refused);
    return {
      port: info.port,
      version: String(hello.version ?? info.version),
      apiVersion: String(hello.api_version),
      client,
      pageUrl: (next) =>
        `http://127.0.0.1:${info.port}/launch?${new URLSearchParams({ token: info.token, next }).toString()}`,
      request: (path, init) => {
        const request = new Request(`http://127.0.0.1:${info.port}${path}`, init);
        request.headers.set("Authorization", `Bearer ${info.token}`);
        return this.fetch(request);
      },
      // Node's WebSocket (undici) takes headers, which the DOM type does not show.
      openEvents: () =>
        new (WebSocket as unknown as new (url: string, init: { headers: Record<string, string> }) => EventSocket)(
          `ws://127.0.0.1:${info.port}/api/v1/events`,
          { headers: { Authorization: `Bearer ${info.token}` } },
        ),
    };
  }

  /** Whether the server on the file's port answers a fresh challenge with the token's HMAC (`/api/v1/prove`),
   * asked without the token and compared in constant time. */
  private async proves(info: Discovery, timeoutMs: number): Promise<boolean> {
    const challenge = randomBytes(24).toString("base64url");
    const expected = Buffer.from(proofFor(info.token, challenge));
    try {
      const r = await this.fetch(
        new Request(`http://127.0.0.1:${info.port}/api/v1/prove?${new URLSearchParams({ challenge }).toString()}`, {
          signal: AbortSignal.timeout(timeoutMs),
        }),
      );
      if (!r.ok) return false;
      const proof = Buffer.from(String(((await r.json()) as { proof?: unknown }).proof ?? ""));
      return proof.length === expected.length && timingSafeEqual(proof, expected);
    } catch {
      return false; // a file left by a server that is gone, or another program on its port
    }
  }

  /** Whether the file's port holds a Code-Ithax server from before `/prove`: it refuses `/prove` (401 or
   * 404) and refuses `/hello` without the token the way Code-Ithax does (`unauthorized`). */
  private async olderServer(info: Discovery): Promise<boolean> {
    const base = `http://127.0.0.1:${info.port}/api/v1`;
    try {
      const prove = await this.fetch(
        new Request(`${base}/prove?challenge=${"c".repeat(16)}`, { signal: AbortSignal.timeout(2000) }),
      );
      if (prove.status !== 401 && prove.status !== 404) return false;
      const hello = await this.fetch(new Request(`${base}/hello`, { signal: AbortSignal.timeout(2000) }));
      return hello.status === 401 && ((await hello.json()) as { code?: unknown }).code === "unauthorized";
    } catch {
      return false;
    }
  }

  private client(info: Discovery): ApiClient {
    const base = this.fetch;
    const authed = (input: RequestInfo | URL, init?: RequestInit) => {
      const request = new Request(input, init);
      request.headers.set("Authorization", `Bearer ${info.token}`);
      return base(request);
    };
    return createApiClient({ baseUrl: `http://127.0.0.1:${info.port}`, fetch: authed as typeof fetch });
  }
}

/** The answer only a holder of `token` can give to `challenge` (the server's `prove_token`). */
export function proofFor(token: string, challenge: string): string {
  return createHmac("sha256", token).update(`codeithax-prove:${challenge}`).digest("hex");
}
