import { readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";

/** What `codeithax serve` writes to its discovery file (`cli.py`, `_write_discovery`). */
export type Discovery = { pid: number; port: number; token: string; version: string };

/**
 * Where the server writes `server.json`, by the same rule as `core/paths.py` `runtime_dir()`:
 * `$XDG_RUNTIME_DIR/codeithax`, else `run` under `$CODEITHAX_HOME` (default `~/.codeithax`).
 */
export function discoveryPath(env: NodeJS.ProcessEnv = process.env, home: string = homedir()): string {
  if (env.XDG_RUNTIME_DIR) return join(env.XDG_RUNTIME_DIR, "codeithax", "server.json");
  const base = env.CODEITHAX_HOME ? expandHome(env.CODEITHAX_HOME, home) : join(home, ".codeithax");
  return join(base, "run", "server.json");
}

function expandHome(path: string, home: string): string {
  return path === "~" || path.startsWith("~/") || path.startsWith("~\\") ? join(home, path.slice(1)) : path;
}

/** The discovery file's contents, or null when it is missing, unreadable or not what the server writes. */
export async function readDiscovery(path: string): Promise<Discovery | null> {
  let raw: unknown;
  try {
    raw = JSON.parse(await readFile(path, "utf-8"));
  } catch {
    return null;
  }
  if (typeof raw !== "object" || raw === null) return null;
  const d = raw as Record<string, unknown>;
  const port = d.port;
  if (typeof port !== "number" || !Number.isInteger(port) || port < 1 || port > 65535) return null;
  if (typeof d.token !== "string" || d.token === "") return null;
  return {
    pid: typeof d.pid === "number" ? d.pid : 0,
    port,
    token: d.token,
    version: typeof d.version === "string" ? d.version : "",
  };
}
