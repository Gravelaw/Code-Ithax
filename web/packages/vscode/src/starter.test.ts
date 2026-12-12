import { EventEmitter } from "node:events";
import { describe, expect, it, vi } from "vitest";
import { makeStarter, serverEnv } from "./starter.ts";

describe("serverEnv", () => {
  it("keeps what the server needs and drops the editor's secrets and hooks", () => {
    const env = serverEnv({
      PATH: "/usr/bin",
      Path: "C:\\\\bin",
      HOME: "/home/a",
      XDG_RUNTIME_DIR: "/run/user/1",
      CODEITHAX_HOME: "/data/ci",
      LANG: "C.UTF-8",
      SECRET_TOKEN: "s3cret",
      AWS_SECRET_ACCESS_KEY: "k",
      ELECTRON_RUN_AS_NODE: "1",
      VSCODE_IPC_HOOK: "/tmp/x.sock",
      PYTHONPATH: "/proj",
      NODE_OPTIONS: "--require /proj/x.js",
    });
    expect(env).toEqual({
      PATH: "/usr/bin",
      Path: "C:\\\\bin",
      HOME: "/home/a",
      XDG_RUNTIME_DIR: "/run/user/1",
      CODEITHAX_HOME: "/data/ci",
      LANG: "C.UTF-8",
    });
  });
});

describe("makeStarter", () => {
  it("starts the program detached in the given folder with the filtered environment", async () => {
    const child = Object.assign(new EventEmitter(), { unref: vi.fn() });
    const spawn = vi.fn(() => {
      queueMicrotask(() => child.emit("spawn"));
      return child;
    });
    const start = makeStarter(spawn, { PATH: "/bin", SECRET_TOKEN: "s" }, "/home/a");
    await start("codeithax", ["serve", "--headless", "--quiet"]);
    expect(spawn).toHaveBeenCalledWith("codeithax", ["serve", "--headless", "--quiet"], {
      cwd: "/home/a",
      env: { PATH: "/bin" },
      detached: true,
      stdio: "ignore",
      windowsHide: true,
    });
    expect(child.unref).toHaveBeenCalled();
  });

  it("fails when the program cannot start", async () => {
    const child = Object.assign(new EventEmitter(), { unref: vi.fn() });
    const spawn = vi.fn(() => {
      queueMicrotask(() => child.emit("error", new Error("spawn nope ENOENT")));
      return child;
    });
    await expect(makeStarter(spawn, {}, "/home/a")("nope", [])).rejects.toThrow("ENOENT");
  });
});
