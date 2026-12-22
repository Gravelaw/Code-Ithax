#!/usr/bin/env node
// NFR-11, WCAG 2.1 AA 1.4.10 (reflow): every screen works in a window of 320 by 256 CSS pixels, which is
// a 1280 by 1024 window zoomed to 400%.
//
// Indexes examples/tinyshop in a scratch CODEITHAX_HOME, serves it and opens each screen in Chromium at
// that size. Fails when the page scrolls sideways, when a pane is squeezed so its content is cut off, when
// something sticks out of the window outside a box that scrolls on its own (tables, code and the drawings,
// which the criterion exempts), or when the palette runs past the window's bottom. With `sideways` it names
// what scrolls on its own, to be looked at by a person.
//
// Needs the web app built (scripts/check_web.sh build) and Node with Playwright and its Chromium (not a
// project dependency):
//   NODE_PATH=<global node_modules> node scripts/reflow_check.mjs [sideways]
import { execFileSync, spawn } from "node:child_process";
import { cpSync, existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

// Loaded through require, so a Playwright installed globally is found through NODE_PATH.
const { chromium } = createRequire(import.meta.url)("playwright");
const repo = join(dirname(fileURLToPath(import.meta.url)), "..");
const [WIDTH, HEIGHT] = [320, 256];
const SCREENS = [
  "overview", "flows", "tests", "impact", "changes", "errors", "notes", "bookmarks",
  "stats", "summaries", "index-status", "jobs", "settings", "workspaces",
];
const scratch = mkdtempSync(join(tmpdir(), "cx-reflow-"));
const root = join(scratch, "tinyshop");
const env = { ...process.env, CODEITHAX_HOME: join(scratch, "home") };
delete env.XDG_RUNTIME_DIR; // the server's discovery file goes under the scratch home
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** What breaks reflow on the page now, and what scrolls sideways in a box of its own. */
function measure(width) {
  const name = (e) => (typeof e.className === "string" && e.className) || e.tagName.toLowerCase();
  const problems = [];
  const sideways = new Set();
  const page = document.documentElement;
  if (page.scrollWidth > width) problems.push(`the page is ${page.scrollWidth} px wide`);
  for (const pane of document.querySelectorAll(".cx-topbar, .cx-nav, .cx-main, .cx-inspector, .cx-status"))
    if (pane.scrollHeight > pane.clientHeight + 1)
      problems.push(`${name(pane)} shows ${pane.clientHeight} of ${pane.scrollHeight} px`);
  for (const e of document.querySelectorAll("body *")) {
    const box = e.getBoundingClientRect();
    if (box.width < 1 || box.height < 1 || box.right <= width + 1) continue;
    let scroller = e.parentElement;
    while (scroller && !(/auto|scroll/.test(getComputedStyle(scroller).overflowX) && scroller.scrollWidth > scroller.clientWidth))
      scroller = scroller.parentElement;
    // In the main pane itself only a table may be wider: text and controls there must fit.
    if (!scroller || (scroller.matches(".cx-main, .cx-inspector") && !e.closest("table")))
      problems.push(`${name(e)} ends at ${Math.round(box.right)} px`);
    else sideways.add(name(scroller));
  }
  return { problems: problems.slice(0, 5), sideways: [...sideways] };
}

let server;
let browser;
let failed = false;
try {
  cpSync(join(repo, "examples", "tinyshop"), root, { recursive: true });
  execFileSync("uv", ["run", "codeithax", "index", root], { cwd: repo, env, stdio: "ignore" });
  server = spawn("uv", ["run", "codeithax", "serve", "--open", root, "--no-index", "--no-watch", "--no-precise", "--headless", "--quiet"], {
    cwd: repo,
    env,
    stdio: "ignore",
  });
  const found = join(env.CODEITHAX_HOME, "run", "server.json");
  for (let i = 0; i < 120 && !existsSync(found); i++) await sleep(250);
  await sleep(500);
  const { port, token } = JSON.parse(readFileSync(found, "utf8"));
  const at = `http://127.0.0.1:${port}`;
  browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: WIDTH, height: HEIGHT } });
  await page.goto(`${at}/launch?token=${token}`);
  await page.waitForSelector(".cx-main");
  const symbol = await page.evaluate(async () => {
    const [ws] = await (await fetch("/api/v1/ws")).json();
    const { entries } = await (await fetch(`/api/v1/ws/${ws.id}/flows`)).json();
    return encodeURIComponent(entries[0].id);
  });
  const paths = [
    "explorer",
    ...["code", "relations", "tests", "notes", "history", "run"].map((tab) => `explorer?symbol=${symbol}&tab=${tab}`),
    ...["project", "file"].map((zoom) => `explorer?symbol=${symbol}&zoom=${zoom}`),
    `explorer?symbol=${symbol}&view=split`,
    `read?symbol=${symbol}`,
    `flows?entry=${symbol}`,
    `impact?symbol=${symbol}`,
    ...SCREENS,
  ];
  const report = (what, { problems, sideways }) => {
    failed ||= problems.length > 0;
    const more = process.argv[2] === "sideways" && sideways.length > 0 ? ` (sideways: ${sideways.join("; ")})` : "";
    console.log(`${problems.length > 0 ? "FAIL" : "ok  "} ${what}${more}${problems.map((p) => `\n       ${p}`).join("")}`);
  };
  for (const path of paths) {
    await page.goto(`${at}/${path}`);
    await page.waitForLoadState("networkidle").catch(() => {}); // the live socket may keep it busy
    await sleep(300);
    report(decodeURIComponent(path), await page.evaluate(measure, WIDTH));
  }
  await page.keyboard.press("Control+k");
  await page.keyboard.type("s");
  await page.waitForSelector(".cx-palette-item");
  const bottom = await page.evaluate(() => document.querySelector(".cx-palette").getBoundingClientRect().bottom);
  report("the palette", { problems: bottom > HEIGHT ? [`it ends at ${Math.round(bottom)} px`] : [], sideways: [] });
} finally {
  await browser?.close();
  server?.kill();
  await sleep(300);
  rmSync(scratch, { recursive: true, force: true });
}
process.exit(failed ? 1 : 0);
