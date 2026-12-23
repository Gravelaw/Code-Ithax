#!/usr/bin/env node
// NFR-04: the Overview stays smooth (above 30 frames per second) at its cap of 2,000 boxes.
//
// Builds the benchmark project of scripts/bench_index.py (one folder of N modules, each importing three
// others), indexes it in a scratch CODEITHAX_HOME, serves it and opens the Overview on that folder, which
// draws its files at the 2,000-box cap. In Chromium it then counts animation frames while the pointer
// sweeps over the boxes (each box entered redraws its dependencies on top) and while the drawing scrolls.
// With 400 modules or fewer it also hides boxes, so that the others glide to new places.
// Prints the frame rate and the slowest frames of each, and exits 1 when a rate is 30 or under.
//
// Needs Node with Playwright and its Chromium (not a project dependency):
//   NODE_PATH=<global node_modules> node scripts/overview_fps.mjs [modules=2100]
import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

// Loaded through require, so a Playwright installed globally is found through NODE_PATH.
const { chromium } = createRequire(import.meta.url)("playwright");
const repo = join(dirname(fileURLToPath(import.meta.url)), "..");
const modules = Number(process.argv[2] ?? 2100);
const FLOOR = 30;
const scratch = mkdtempSync(join(tmpdir(), "cx-fps-"));
const root = join(scratch, "project");
const env = { ...process.env, CODEITHAX_HOME: join(scratch, "home") };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Frames counted by requestAnimationFrame while `act` runs: the rate, and the 95th percentile and longest
 * gap between frames in milliseconds. */
async function frames(page, act) {
  await page.evaluate(() => {
    const w = window;
    const gaps = [];
    const run = { on: true }; // of this count only: one loop going on from the count before would add its frames
    w.__frames = { gaps, run };
    let last = performance.now();
    const tick = (t) => {
      gaps.push(t - last);
      last = t;
      if (run.on) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  const start = Date.now();
  await act();
  const seconds = (Date.now() - start) / 1000;
  const gaps = await page.evaluate(() => {
    window.__frames.run.on = false;
    return window.__frames.gaps;
  });
  const sorted = [...gaps].sort((a, b) => a - b);
  return {
    fps: gaps.length / seconds,
    p95: sorted[Math.floor(sorted.length * 0.95)] ?? 0,
    worst: sorted.at(-1) ?? 0,
  };
}

let server;
let browser;
try {
  execFileSync(
    "uv",
    ["run", "python", "-c", `import sys; sys.path.insert(0, "scripts"); from pathlib import Path; from bench_index import make_project; make_project(Path(sys.argv[1]), ${modules})`, root],
    { cwd: repo, env, stdio: "inherit" },
  );
  execFileSync("uv", ["run", "codeithax", "index", root], { cwd: repo, env, stdio: "inherit" });
  server = spawn("uv", ["run", "codeithax", "serve", "--open", root, "--no-index", "--no-watch", "--no-precise", "--headless", "--quiet"], {
    cwd: repo,
    env,
    stdio: "ignore",
  });
  const found = join(env.CODEITHAX_HOME, "run", "server.json");
  for (let i = 0; i < 120 && !existsSync(found); i++) await sleep(250);
  await sleep(1000);
  const { port, token } = JSON.parse(readFileSync(found, "utf8"));
  browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  await page.goto(`http://127.0.0.1:${port}/launch?token=${token}`);
  await page.waitForURL(/explorer|overview|workspaces/);
  await page.goto(`http://127.0.0.1:${port}/overview?path=pkg`);
  const boxes = page.locator("button.cx-mod");
  await page.waitForFunction((n) => document.querySelectorAll("button.cx-mod").length >= n, Math.min(modules, 2000), {
    timeout: 120_000,
  });
  // The Files pane draws a row per file after the boxes: count frames once the page has settled.
  await page.waitForFunction((n) => document.querySelectorAll('.cx-side [role="row"]').length > n, modules, {
    timeout: 120_000,
  });
  await sleep(1500);
  const count = await boxes.count();
  const canvas = page.locator(".cx-overview-canvas");
  const box = await canvas.boundingBox();
  if (!box) throw new Error("the Overview drew no canvas");
  // Sweep the pointer over the boxes in view, row by row, as a person reading the map would.
  const hover = await frames(page, async () => {
    for (let pass = 0; pass < 3; pass++)
      for (let y = box.y + 20; y < Math.min(box.y + box.height, 880); y += 16)
        await page.mouse.move(box.x + 40 + ((y * 7) % Math.max(box.width - 80, 1)), y, { steps: 2 });
  });
  const scroll = await frames(page, async () => {
    await page.mouse.move(box.x + box.width / 2, box.y + 200);
    for (let i = 0; i < 40; i++) {
      await page.mouse.wheel(0, 120);
      await sleep(16);
    }
    for (let i = 0; i < 40; i++) {
      await page.mouse.wheel(120, 0);
      await sleep(16);
    }
  });
  // Up to 400 boxes glide to their new places when one is hidden (ADR-98): three moves of 350 ms.
  const glide =
    count <= 400
      ? await frames(page, async () => {
          for (let i = 0; i < 3; i++) {
            await page.locator("button.cx-mod-hide").first().evaluate((b) => b.click());
            await sleep(400);
          }
        })
      : undefined;
  const line = (name, r) =>
    `${name}: ${r.fps.toFixed(1)} frames per second, 95th percentile frame ${r.p95.toFixed(1)} ms, slowest ${r.worst.toFixed(1)} ms`;
  console.log(`Overview of ${count} file boxes (${modules} modules)`);
  console.log(line("pointer over boxes", hover));
  console.log(line("scrolling", scroll));
  if (glide) console.log(line("boxes gliding", glide));
  process.exitCode = [hover, scroll, glide].every((r) => !r || r.fps > FLOOR) ? 0 : 1;
} finally {
  await browser?.close();
  server?.kill();
  rmSync(scratch, { recursive: true, force: true });
}
