#!/usr/bin/env node
// NFR-11, WCAG 2.1 AA 1.4.10 (reflow): every screen works in a window of 320 by 256 CSS pixels, which is
// a 1280 by 1024 window zoomed to 400%.
//
// Indexes a copy of examples/tinyshop in a scratch CODEITHAX_HOME, serves it, gives it tests with results, a
// note, a bookmark and a traced error, and opens each screen in Chromium at that size, with a row picked where
// the screen has a list. Fails when the page scrolls sideways, when a pane is squeezed so its content is cut off, when
// something sticks out of the window outside a box that scrolls on its own (tables, code and the drawings,
// which the criterion exempts), when the palette runs past the window's
// bottom, or when picking a row leaves its inspector out of sight. With `sideways` it names
// what scrolls on its own, to be looked at by a person.
//
// Needs the web app built (scripts/check_web.sh build) and Node with Playwright and its Chromium (not a
// project dependency):
//   NODE_PATH=<global node_modules> node scripts/reflow_check.mjs [sideways]
import { execFileSync, spawn } from "node:child_process";
import { appendFileSync, cpSync, existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

// Loaded through require, so a Playwright installed globally is found through NODE_PATH.
const { chromium } = createRequire(import.meta.url)("playwright");
const repo = join(dirname(fileURLToPath(import.meta.url)), "..");
const [WIDTH, HEIGHT] = [320, 256];
const SCREENS = [
  ...["overview", "flows", "tests", "impact", "changes", "errors", "notes", "bookmarks"],
  ...["stats", "summaries", "index-status", "jobs", "settings", "workspaces"],
];
/** The screens with a list and an inspector, and a row to pick in each. */
const PICKS = {
  flows: '[aria-label="Entry points"] button',
  tests: ".cx-tests-table td button",
  notes: ".cx-note-card",
  bookmarks: '[aria-label="Bookmarks"] .cx-edge-row',
  jobs: '[aria-label="Ended jobs"] button',
  workspaces: '[aria-label="Workspaces"] button',
  "index-status": ".cx-row",
  errors: '[aria-label="Errors list"] button',
};
/** Where each shows what was picked: the inspector, but the main pane for an error (its headline) and a flow. */
const SHOWN_IN = { errors: ".cx-errors-head", flows: ".cx-story" };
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
  for (const pane of document.querySelectorAll(".cx-topbar, .cx-nav, .cx-menubar, .cx-main, .cx-inspector, .cx-status"))
    if (pane.scrollHeight > pane.clientHeight + 1)
      problems.push(`${name(pane)} shows ${pane.clientHeight} of ${pane.scrollHeight} px`);
  for (const e of document.querySelectorAll("body *")) {
    const box = e.getBoundingClientRect();
    if (box.width < 1 || box.height < 1 || box.right <= width + 1) continue;
    let scroller = e.parentElement;
    while (scroller && !(/auto|scroll/.test(getComputedStyle(scroller).overflowX) && scroller.scrollWidth > scroller.clientWidth))
      scroller = scroller.parentElement;
    // In the main pane itself only a table may be wider: text and controls there must fit.
    if (!scroller || (scroller.matches(".cx-main, .cx-inspector, .cx-reading-mode") && !e.closest("table")))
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
  // A change since the last commit, for Changes.
  const git = (...args) => execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.com", ...args], { cwd: root, stdio: "ignore" });
  git("init", "-q");
  git("add", "-A");
  git("commit", "-qm", "start");
  appendFileSync(join(root, "tinyshop", "cart.py"), "\n\ndef a_new_function():\n    return 1\n");
  execFileSync("uv", ["run", "codeithax", "trust", root], { cwd: repo, env, stdio: "ignore" });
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
  // A symbol with callers, callees and tests, and something in every list.
  const symbol = encodeURIComponent("py:tinyshop/cart.py:Cart.total");
  await page.evaluate(async (id) => {
    const [ws] = await (await fetch("/api/v1/ws")).json();
    const send = async (path, body) => {
      const headers = { "Content-Type": "application/json" };
      const res = await fetch(`/api/v1/ws/${ws.id}/${path}`, { method: "POST", headers, body: JSON.stringify(body) });
      if (!res.ok) throw new Error(`POST ${path}: ${res.status} ${await res.text()}`);
      return res.json();
    };
    const symbol_id = decodeURIComponent(id);
    await send("notes", { symbol_id, body: "Prices are in cents: `a_long_name_without_any_space_to_break_the_line_at`." });
    await send("bookmarks", { symbol_id, category: "Prices", comment: "Where rounding happens" });
    const trace = [
      "Traceback (most recent call last):",
      '  File "tinyshop/cart.py", line 12, in total',
      "    return add(items)",
      "ZeroDivisionError: division by zero",
    ];
    await send("errors", { trace: trace.join("\n") });
    const ended = async ({ job_id }) => {
      for (let i = 0; i < 120; i++) {
        const items = await (await fetch(`/api/v1/ws/${ws.id}/jobs`)).json();
        const job = items.find((j) => j.id === job_id);
        if (job && !["queued", "running"].includes(job.state)) return job.state;
        await new Promise((r) => setTimeout(r, 250));
      }
    };
    await ended(await send("tests/discover", {}));
  }, symbol);
  const paths = [
    "explorer",
    ...["code", "relations", "tests", "notes", "history", "run"].map((tab) => `explorer?symbol=${symbol}&tab=${tab}`),
    ...["project", "file"].map((zoom) => `explorer?symbol=${symbol}&zoom=${zoom}`),
    ...["graph", "split"].map((view) => `explorer?symbol=${symbol}&view=${view}`),
    `read?symbol=${symbol}`,
    `flows?entry=${encodeURIComponent("py:tinyshop/__main__.py:<module>")}`,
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
  for (const [path, row] of Object.entries(PICKS)) {
    await page.goto(`${at}/${path}`);
    await page.locator(row).first().click({ timeout: 10_000 });
    await sleep(500);
    const found = await page.evaluate(measure, WIDTH);
    const part = SHOWN_IN[path] ?? ".cx-inspector";
    const top = await page.evaluate((p) => document.querySelector(p)?.getBoundingClientRect().top ?? Infinity, part);
    if (top >= HEIGHT) found.problems.push(`${part} starts at ${Math.round(top)} px, out of sight`);
    report(`${path}, a row picked`, found);
  }
  // The saved views' list, with one saved from each screen that has it.
  for (const path of [`explorer?symbol=${symbol}`, "overview"]) {
    await page.goto(`${at}/${path}`);
    await page.getByRole("button", { name: "Saved views" }).click();
    await page.getByLabel("Name", { exact: true }).fill(`What ${decodeURIComponent(path)} shows, by name`);
    await page.getByRole("button", { name: "Save this view" }).click();
    await page.locator(".cx-saved-view").first().waitFor();
    report(`${decodeURIComponent(path)}, its saved views`, await page.evaluate(measure, WIDTH));
  }
  // The screens in a menu bar at the top (Settings, Appearance).
  await page.evaluate(() => localStorage.setItem("codeithax.layout", '{"state":{"nav":"top"},"version":0}'));
  await page.goto(`${at}/tests`);
  await page.waitForSelector(".cx-menubar");
  report("tests, with the menu bar", await page.evaluate(measure, WIDTH));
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
