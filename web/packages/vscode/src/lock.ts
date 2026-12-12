import { randomUUID } from "node:crypto";
import { link, mkdir, readFile, rename, rm, stat, writeFile } from "node:fs/promises";
import { dirname } from "node:path";

/**
 * The start lock (ADR-60 addendum): only the window that takes it starts a server. Returns the
 * lock's nonce when this caller holds it, `null` when another starter holds a fresh one, and `""`
 * when the folder cannot hold a lock (starting then goes on, unlocked). A lock older than `staleMs`
 * (its starter died) is taken over.
 */
export async function takeLock(path: string, staleMs: number): Promise<string | null> {
  const nonce = `${process.pid}:${randomUUID()}`;
  for (let tries = 0; tries < 2; tries++) {
    try {
      await mkdir(dirname(path), { recursive: true, mode: 0o700 });
      await writeFile(path, nonce, { flag: "wx", mode: 0o600 });
      return nonce;
    } catch (e) {
      if ((e as NodeJS.ErrnoException).code !== "EEXIST") return "";
      const seen = await readFile(path, "utf-8").catch(() => null);
      const age = await stat(path).then(
        (st) => Date.now() - st.mtimeMs,
        () => Number.POSITIVE_INFINITY,
      );
      if (age < staleMs || seen === null || !(await takeOver(path, seen))) return null;
    }
  }
  return null;
}

/**
 * Moves the stale lock whose content was `seen` aside and deletes it. When what was moved is not
 * that lock (another window took it over and made a fresh one in between), it goes back where it
 * was, unless a lock is there again, and false says to wait for that starter.
 */
export async function takeOver(path: string, seen: string): Promise<boolean> {
  const aside = `${path}.${randomUUID()}.stale`;
  try {
    await rename(path, aside);
  } catch {
    return false;
  }
  const moved = await readFile(aside, "utf-8").catch(() => null);
  if (moved === seen) {
    await rm(aside, { force: true });
    return true;
  }
  await link(aside, path).catch(() => undefined); // never over a lock made since
  await rm(aside, { force: true });
  return false;
}

/** Gives the lock up, if this caller still holds it. */
export async function releaseLock(path: string, nonce: string): Promise<void> {
  if (nonce && (await readFile(path, "utf-8").catch(() => null)) === nonce) await rm(path, { force: true });
}
