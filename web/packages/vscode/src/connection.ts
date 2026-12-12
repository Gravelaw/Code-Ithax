import { mkdir, rename, rm, stat, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { type ApiClient, createApiClient } from "@codeithax/api-client";
import { type Discovery, readDiscovery } from "./discovery.ts";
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
};

/** A failure to reach a usable server, with a message for the user. */
export class ConnectError extends Error {
  override name = "ConnectError";
}

const HEADLESS = ["serve", "--headless", "--quiet"];

/**
 * Takes the start lock: true when this caller made the file, or the one there is older than
 * `staleMs` (its starter died), or the folder cannot hold one (then starting goes on, unlocked).
 */
async function takeLock(path: string, staleMs: number): Promise<boolean> {
  for (let tries = 0; tries < 2; tries++) {
    try {
      await mkdir(dirname(path), { recursive: true, mode: 0o700 });
      await writeFile(path, String(process.pid), { flag: "wx", mode: 0o600 });
      return true;
    } catch (e) {
      if ((e as NodeJS.ErrnoException).code !== "EEXIST") return true;
      const age = await stat(path).then(
        (st) => Date.now() - st.mtimeMs,
        () => Number.POSITIVE_INFINITY,
      );
      if (age < staleMs) return false;
      // Take the stale lock over by moving it aside under a name of our own: of two windows that saw
      // it stale, only one rename succeeds, so the other cannot remove a lock just taken.
      const aside = `${path}.${process.pid}.${Date.now()}.stale`;
      try {
        await rename(path, aside);
      } catch {
        return false;
      }
      await rm(aside, { force: true });
    }
  }
  return false;
}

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
    const mine = await takeLock(lock, timeout + 5000);
    try {
      if (mine) {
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
      if (mine) await rm(lock, { force: true });
    }
  }

  /** The server the discovery file names when it answers with its token; its API version checked. */
  private async probe(timeoutMs: number): Promise<Server | null> {
    const info = await readDiscovery(this.opts.discoveryFile);
    if (info === null) return null;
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
    };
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
