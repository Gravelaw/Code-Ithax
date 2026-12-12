import type { SpawnOptions } from "node:child_process";
import type { Starter } from "./connection.ts";

/**
 * The variables a started server keeps (the server's own `runner/limits.py` `ENV_ALLOW`, without
 * PYTHONPATH and NODE_PATH, plus where the server keeps its files, so it writes the discovery file
 * where the extension looks). Everything else the editor was started with stays out: tokens, keys,
 * VS Code's own `ELECTRON_RUN_AS_NODE` and `VSCODE_*` hooks.
 */
const KEEP = new Set(
  [
    "PATH",
    "HOME",
    "USERPROFILE",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "APPDATA",
    "LOCALAPPDATA",
    "SHELL",
    "USER",
    "LOGNAME",
    "XDG_RUNTIME_DIR",
    "CODEITHAX_HOME",
  ].map((k) => k.toUpperCase()),
);

/** The environment a started server gets: only the kept variables (names compared case-blind, as Windows does). */
export function serverEnv(env: NodeJS.ProcessEnv): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(env)) if (v !== undefined && KEEP.has(k.toUpperCase())) out[k] = v;
  return out;
}

type Spawn = (
  command: string,
  args: string[],
  options: SpawnOptions,
) => { once(event: "error" | "spawn", f: (e: Error) => void): unknown; unref(): void };

/** Starts the server detached, in the given folder (the user's home, never the project's), with `serverEnv`. */
export function makeStarter(spawn: Spawn, env: NodeJS.ProcessEnv, cwd: string): Starter {
  return (command, args) =>
    new Promise((resolve, reject) => {
      const child = spawn(command, args, {
        cwd,
        env: serverEnv(env),
        detached: true,
        stdio: "ignore",
        windowsHide: true,
      });
      child.once("error", reject);
      child.once("spawn", () => {
        child.unref();
        resolve();
      });
    });
}
