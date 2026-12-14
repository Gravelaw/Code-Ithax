// Which symbols can run as a block (RUN-01): pure, so the VS Code extension host can ask it too.

/** The source files a block can run from, by language (ADR-57, ADR-59, ADR-63, ADR-64): JSX and TSX
 * files run only in the project's Vitest or Jest, and the server says so when it has neither; C++ runs
 * from source files, not headers. */
export const SUFFIXES: Record<string, string[]> = {
  py: [".py"],
  js: [".js", ".mjs", ".cjs", ".jsx"],
  ts: [".ts", ".mts", ".cts", ".tsx"],
  cpp: [".cpp", ".cc", ".cxx", ".c++"],
};

/** Whether a symbol can be run on its own, as the server decides: a function or method in a file of a
 * language blocks run, but not a JavaScript `#private` method, a C++ `main`, constructor or destructor. */
export function runnable(s: { lang: string; kind: string; path: string; name: string; qualname: string }): boolean {
  if (s.kind !== "function" && s.kind !== "method") return false;
  if (!(SUFFIXES[s.lang] ?? []).some((x) => s.path.endsWith(x))) return false;
  if ((s.lang === "js" || s.lang === "ts") && s.name.startsWith("#")) return false;
  if (s.lang === "cpp") {
    const parts = (s.qualname.split("#")[0] ?? "").split("::");
    if (parts.length === 1 && parts[0] === "main") return false;
    if (s.kind === "method" && parts.length > 1 && s.name.replace(/^~/, "") === parts[parts.length - 2]) return false;
  }
  return true;
}
