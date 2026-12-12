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
};

export type Server = { port: number; version: string; apiVersion: string; client: ApiClient };

/** A failure to reach a usable server, with a message for the user. */
export class ConnectError extends Error {
  override name = "ConnectError";
}

const HEADLESS = ["serve", "--headless", "--quiet"];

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

  /** The workspace id of a folder, opening it on the server (which indexes it) the first time. */
  workspace(root: string): Promise<string> {
    let id = this.folders.get(root);
    if (id === undefined) {
      id = this.connect().then(async ({ client }) => {
        const { data } = await client.POST("/api/v1/ws", { body: { root } });
        if (!data) throw new ConnectError(`The server did not open ${root}.`);
        return data.id;
      });
      id.catch(() => this.folders.delete(root));
      this.folders.set(root, id);
    }
    return id;
  }

  private async attach(): Promise<Server> {
    const found = await this.probe();
    if (found) return found;
    const command = this.opts.startCommand();
    if (command === null || command.length === 0 || !command[0]) {
      throw new ConnectError("No Code-Ithax server is running. Start one with: codeithax serve");
    }
    const [program, ...first] = command as [string, ...string[]];
    try {
      await this.opts.start(program, [...first, ...HEADLESS]);
    } catch (e) {
      throw new ConnectError(
        `Could not start the Code-Ithax server with ${program} (${(e as Error).message}). ` +
          "Install codeithax, or set codeithax.server.command in your user settings.",
      );
    }
    const deadline = Date.now() + (this.opts.startTimeoutMs ?? 20_000);
    while (Date.now() < deadline) {
      await this.sleep(250);
      const started = await this.probe();
      if (started) return started;
    }
    throw new ConnectError("The Code-Ithax server did not start in time (see ~/.codeithax/logs).");
  }

  /** The server the discovery file names when it answers with its token; its API version checked. */
  private async probe(): Promise<Server | null> {
    const info = await readDiscovery(this.opts.discoveryFile);
    if (info === null) return null;
    const client = this.client(info);
    let hello: Record<string, unknown> | undefined;
    try {
      hello = (await client.GET("/api/v1/hello", { signal: AbortSignal.timeout(2000) })).data;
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
