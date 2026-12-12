import type { components } from "@codeithax/api-client";

export type Test = components["schemas"]["TestOut"];

/** A test's name in the Testing view: its ID after the file (`file::Class::name` gives `Class::name`). */
export function testLabel(test: Test): string {
  const at = test.id.indexOf("::");
  return at >= 0 ? test.id.slice(at + 2) : test.id;
}

/** Tests grouped by file, files and tests in name order; tests with no file under "". */
export function testsByFile(tests: readonly Test[]): [string, Test[]][] {
  const files = new Map<string, Test[]>();
  for (const t of tests) {
    const key = t.file ?? "";
    files.set(key, [...(files.get(key) ?? []), t]);
  }
  return [...files.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([file, list]) => [file, list.sort((x, y) => (x.line ?? 0) - (y.line ?? 0) || x.id.localeCompare(y.id))]);
}

/** What a test's last result means for VS Code's Testing view; null when it has not run. */
export function outcome(test: Test): "passed" | "failed" | "skipped" | "errored" | null {
  if (test.collect_error) return "errored";
  switch (test.last_status) {
    case "passed":
      return "passed";
    case "failed":
      return "failed";
    case "skipped":
      return "skipped";
    case "error":
      return "errored";
    default:
      return null;
  }
}
