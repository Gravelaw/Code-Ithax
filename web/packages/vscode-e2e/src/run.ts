/**
 * Runs the VS Code extension's end-to-end suite (VSC-01, -02, -04, -06; build plan Phase 5): downloads VS Code once
 * (cached in `.vscode-test`), opens a small Python folder with the extension under development and no
 * other extension, and lets the extension start a Code-Ithax server from this repository's environment,
 * in a home and runtime folder of its own. Afterwards the server is stopped and the folders removed.
 * On Linux without a display, run it under `xvfb-run` (scripts/check_e2e.sh does).
 */
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { downloadAndUnzipVSCode, runTests } from "@vscode/test-electron";

const repo = resolve(__dirname, "../../../..");
const VSCODE = process.env.CODEITHAX_E2E_VSCODE ?? "stable";

const A = `def total(xs):
    return sum(xs)


def report(xs):
    return f"total {total(xs)}"
`;
const TEST = `from a import total


def test_total():
    assert total([1, 2]) == 3
`;

/**
 * A `.venv` for the project whose Python finds the pytest of this repository's environment. The server
 * runs a project's tests with the project's own Python, never its own, and the machine's `python3` need
 * not have pytest. Nothing is installed: a .pth file names the folder.
 */
function makeEnvironment(folder: string): void {
  const bin = process.platform === "win32" ? ["Scripts", "python.exe"] : ["bin", "python"];
  const ours = join(repo, ".venv", ...bin);
  const theirs = join(folder, ".venv");
  const packages = (python: string) =>
    execFileSync(python, ["-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], { encoding: "utf8" }).trim();
  execFileSync(ours, ["-m", "venv", "--without-pip", theirs]);
  writeFileSync(join(packages(join(theirs, ...bin)), "repository.pth"), `${packages(ours)}\n`);
}

function stopServer(runtime: string): void {
  const file = join(runtime, "codeithax", "server.json");
  if (!existsSync(file)) return;
  try {
    process.kill(Number(JSON.parse(readFileSync(file, "utf8")).pid));
  } catch {
    // already gone
  }
}

async function main(): Promise<number> {
  // Resolved, as the server stores folders (macOS tmpdir is a link to /private/var/...).
  const root = realpathSync(mkdtempSync(join(tmpdir(), "codeithax-vscode-e2e-")));
  const folder = join(root, "shop");
  const user = join(root, "user");
  const home = join(root, "home");
  const runtime = join(root, "run");
  for (const d of [folder, join(user, "User"), home, runtime]) mkdirSync(d, { recursive: true });
  writeFileSync(join(folder, "a.py"), A);
  writeFileSync(join(folder, "test_a.py"), TEST);
  makeEnvironment(folder);
  const program = join(repo, ".venv", process.platform === "win32" ? "Scripts" : "bin", "codeithax");
  writeFileSync(
    join(user, "User", "settings.json"),
    JSON.stringify({ "codeithax.server.command": [program], "workbench.startupEditor": "none" }),
  );
  // Trusted, so the Testing view's Refresh can discover test_total and the lens above total names it.
  execFileSync(program, ["trust", folder], { env: { ...process.env, CODEITHAX_HOME: home }, stdio: "ignore" });
  try {
    const vscodeExecutablePath = await downloadAndUnzipVSCode(VSCODE);
    await runTests({
      vscodeExecutablePath,
      extensionDevelopmentPath: join(repo, "web", "packages", "vscode"),
      extensionTestsPath: join(__dirname, "suite.js"),
      launchArgs: [
        folder,
        "--disable-extensions",
        "--disable-workspace-trust",
        "--user-data-dir",
        user,
        "--no-sandbox",
      ],
      extensionTestsEnv: { CODEITHAX_HOME: home, XDG_RUNTIME_DIR: runtime, CODEITHAX_E2E_RUNTIME: runtime },
    });
    return 0;
  } catch (e) {
    console.error(e);
    return 1;
  } finally {
    stopServer(runtime);
    rmSync(root, { recursive: true, force: true });
  }
}

void main().then((code) => process.exit(code));
