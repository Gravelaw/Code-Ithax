/**
 * The suite VS Code runs in its extension host (@vscode/test-electron calls `run`). Each check drives
 * the real extension through VS Code's own API, against the Code-Ithax server the extension starts.
 */
import { strict as assert } from "node:assert";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import * as vscode from "vscode";

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Retries `check` until it passes or `ms` runs out, then throws its last failure. */
async function eventually<T>(check: () => Promise<T>, ms = 60_000): Promise<T> {
  const end = Date.now() + ms;
  for (;;) {
    try {
      return await check();
    } catch (e) {
      if (Date.now() > end) throw e;
      await sleep(500);
    }
  }
}

function folder(): vscode.Uri {
  const f = vscode.workspace.workspaceFolders?.[0];
  assert.ok(f, "VS Code opened no folder");
  return f.uri;
}

async function openA(): Promise<vscode.TextEditor> {
  const doc = await vscode.workspace.openTextDocument(vscode.Uri.joinPath(folder(), "a.py"));
  return vscode.window.showTextDocument(doc);
}

/** The position of `name` where it is defined in a.py. */
function at(editor: vscode.TextEditor, name: string): vscode.Position {
  const offset = editor.document.getText().indexOf(`def ${name}`) + 4;
  return editor.document.positionAt(offset);
}

/** Asks the server the extension started, by its discovery file. */
async function get(path: string): Promise<unknown> {
  const found = join(process.env.CODEITHAX_E2E_RUNTIME ?? "", "codeithax", "server.json");
  const { port, token } = JSON.parse(readFileSync(found, "utf8")) as { port: number; token: string };
  const res = await fetch(`http://127.0.0.1:${port}${path}`, { headers: { Authorization: `Bearer ${token}` } });
  assert.equal(res.status, 200, `GET ${path}`);
  return res.json();
}

/** How many test runs the server has finished for the open folder. */
async function testRuns(): Promise<number> {
  const opened = ((await get("/api/v1/ws")) as { id: string; root: string }[]).find((w) => w.root === folder().fsPath);
  assert.ok(opened);
  const jobs = (await get(`/api/v1/ws/${opened.id}/jobs`)) as { type: string; state: string }[];
  return jobs.filter((j) => j.type === "tests.run" && j.state === "done").length;
}

const checks: [string, () => Promise<void>][] = [
  [
    "starts a server when none runs, and connects to it",
    async () => {
      await openA(); // a Python file activates the extension
      const runtime = process.env.CODEITHAX_E2E_RUNTIME ?? "";
      const found = join(runtime, "codeithax", "server.json");
      await eventually(async () => assert.ok(existsSync(found)));
      // The server answers with the token it wrote, and has the folder open: the extension opened it.
      assert.match(String(((await get("/api/v1/hello")) as { api_version: unknown }).api_version), /^1\./);
      await eventually(async () => {
        const roots = ((await get("/api/v1/ws")) as { root: string }[]).map((w) => w.root);
        assert.ok(roots.includes(folder().fsPath), `open folders: ${JSON.stringify(roots)}`);
      });
    },
  ],
  [
    "shows callers, callees and tests above a function (CodeLens)",
    async () => {
      const editor = await openA();
      const lenses = async () => {
        const all = await vscode.commands.executeCommand<vscode.CodeLens[]>(
          "vscode.executeCodeLensProvider",
          editor.document.uri,
          100,
        );
        return all.filter((l) => l.range.start.line === at(editor, "total").line).map((l) => l.command?.title ?? "");
      };
      await eventually(async () => {
        const shown = await lenses();
        // report and test_total call total; the import in test_a.py is not a call.
        assert.ok(shown.includes("2 callers"), `lenses above total: ${JSON.stringify(shown)}`);
        assert.ok(shown.includes("0 callees"), `lenses above total: ${JSON.stringify(shown)}`);
      });
      // Once the Testing view's Refresh has discovered test_total, the tests lens names it.
      await vscode.commands.executeCommand("testing.refreshTests");
      await eventually(async () => {
        const shown = await lenses();
        assert.ok(shown.includes("1 test, not run"), `lenses above total: ${JSON.stringify(shown)}`);
      });
      // Run everything from the Testing view (VSC-04): the server runs it, the lens shows the result.
      await vscode.commands.executeCommand("testing.runAll");
      await eventually(async () => {
        const shown = await lenses();
        assert.ok(shown.includes("1 test"), `lenses above total after the run: ${JSON.stringify(shown)}`);
      }, 120_000);
    },
  ],
  [
    "runs the tests of the symbol at the cursor (Run tests for symbol)",
    async () => {
      const editor = await openA();
      const where = at(editor, "total");
      editor.selection = new vscode.Selection(where, where);
      const ran = await testRuns();
      await vscode.commands.executeCommand("codeithax.runTests"); // returns once the run has ended
      assert.equal(await testRuns(), ran + 1, "one more test run on the server");
    },
  ],
  [
    "describes a function on hover",
    async () => {
      const editor = await openA();
      const hovers = await eventually(async () => {
        const found = await vscode.commands.executeCommand<vscode.Hover[]>(
          "vscode.executeHoverProvider",
          editor.document.uri,
          at(editor, "total"),
        );
        const text = found
          .flatMap((h) => h.contents)
          .map((c) => (typeof c === "string" ? c : c.value))
          .join("\n");
        assert.ok(text.includes("2 callers, 0 callees"), `hover text: ${text}`);
        return text;
      });
      assert.ok(hovers.length > 0);
    },
  ],
  [
    "opens the graph panel on the symbol at the cursor (Show in graph)",
    async () => {
      const editor = await openA();
      const where = at(editor, "report");
      editor.selection = new vscode.Selection(where, where);
      await vscode.commands.executeCommand("codeithax.show.graph");
      await eventually(async () => {
        const tabs = vscode.window.tabGroups.all.flatMap((g) => g.tabs);
        const panel = tabs.find((t) => t.input instanceof vscode.TabInputWebview && t.label === "Code-Ithax");
        assert.ok(panel, `tabs: ${JSON.stringify(tabs.map((t) => t.label))}`);
      }, 20_000);
    },
  ],
];

export async function run(): Promise<void> {
  const failed: string[] = [];
  for (const [name, check] of checks) {
    try {
      await check();
      console.log(`  ✓ ${name}`);
    } catch (e) {
      failed.push(name);
      console.log(`  ✘ ${name}\n    ${String(e).split("\n").join("\n    ")}`);
    }
  }
  console.log(`${checks.length - failed.length} passed, ${failed.length} failed`);
  if (failed.length > 0) throw new Error(`${failed.length} end-to-end check(s) failed`);
}
