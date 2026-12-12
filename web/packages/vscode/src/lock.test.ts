import { mkdtemp, readdir, readFile, utimes, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { releaseLock, takeLock, takeOver } from "./lock.ts";

let dir: string;
let lock: string;
beforeEach(async () => {
  dir = await mkdtemp(join(tmpdir(), "cix-lock-"));
  lock = join(dir, "run", "server.start.lock");
});

const stale = async (content: string) => {
  await takeLock(lock, 1000); // makes the folder
  await writeFile(lock, content);
  const old = new Date(Date.now() - 60_000);
  await utimes(lock, old, old);
};

describe("the start lock", () => {
  it("is held by one caller until it gives it up", async () => {
    const a = await takeLock(lock, 30_000);
    expect(a).toMatch(new RegExp(`^${process.pid}:`));
    expect(await takeLock(lock, 30_000)).toBeNull();
    await releaseLock(lock, "someone else's");
    expect(await takeLock(lock, 30_000)).toBeNull();
    await releaseLock(lock, a ?? "");
    expect(await takeLock(lock, 30_000)).not.toBeNull();
  });

  it("is taken over when its starter left it behind", async () => {
    await stale("1:old");
    const held = await takeLock(lock, 30_000);
    expect(held).not.toBeNull();
    expect(await readFile(lock, "utf-8")).toBe(held);
    expect((await readdir(join(dir, "run"))).filter((f) => f.endsWith(".stale"))).toEqual([]);
  });

  it("goes back when the lock moved aside was not the stale one", async () => {
    // Window B saw "1:old" stale, but window A took it over and made a fresh lock before B's rename.
    await stale("A:fresh");
    expect(await takeOver(lock, "1:old")).toBe(false);
    expect(await readFile(lock, "utf-8")).toBe("A:fresh");
    expect((await readdir(join(dir, "run"))).filter((f) => f.endsWith(".stale"))).toEqual([]);
  });
});
