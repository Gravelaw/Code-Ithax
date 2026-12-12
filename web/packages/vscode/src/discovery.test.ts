import { mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { discoveryPath, readDiscovery } from "./discovery.ts";

describe("discoveryPath", () => {
  it("follows the server's runtime_dir rule", () => {
    expect(discoveryPath({ XDG_RUNTIME_DIR: "/run/user/1000" }, "/home/a")).toBe(
      join("/run/user/1000", "codeithax", "server.json"),
    );
    expect(discoveryPath({ CODEITHAX_HOME: "/data/ci" }, "/home/a")).toBe(join("/data/ci", "run", "server.json"));
    expect(discoveryPath({ CODEITHAX_HOME: "~/ci" }, "/home/a")).toBe(join("/home/a", "ci", "run", "server.json"));
    expect(discoveryPath({}, "/home/a")).toBe(join("/home/a", ".codeithax", "run", "server.json"));
  });
});

describe("readDiscovery", () => {
  it("reads what the server writes and refuses anything else", async () => {
    const dir = await mkdtemp(join(tmpdir(), "cix-"));
    const file = join(dir, "server.json");
    expect(await readDiscovery(file)).toBeNull(); // missing
    await writeFile(file, JSON.stringify({ pid: 7, port: 5123, token: "t", version: "0.9" }));
    expect(await readDiscovery(file)).toEqual({ pid: 7, port: 5123, token: "t", version: "0.9" });
    for (const bad of ["{", "[]", '{"port": "5123", "token": "t"}', '{"port": 70000, "token": "t"}', '{"port": 1}']) {
      await writeFile(file, bad);
      expect(await readDiscovery(file)).toBeNull();
    }
  });
});
