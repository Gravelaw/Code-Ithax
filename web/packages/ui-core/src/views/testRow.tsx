import type { TestRow } from "../model.ts";

type Tone = "pass" | "fail" | "warn" | "neutral";

/** A test's last result as a word and a dot tone; a test that cannot be collected is broken. */
export function testStatus(t: TestRow): { word: string; tone: Tone } {
  if (t.state === "broken") return { word: "Broken", tone: "fail" };
  switch (t.last_status) {
    case "passed":
      return { word: "Passed", tone: "pass" };
    case "failed":
      return { word: "Failed", tone: "fail" };
    case "error":
      return { word: "Error", tone: "fail" };
    case "skipped":
      return { word: "Skipped", tone: "warn" };
    default:
      return { word: "Not run", tone: "neutral" };
  }
}

/** The file a test is in, and its name inside that file. Ids are `framework:file::Class::test[param]`;
 * a file that failed to collect is `framework:file`, with no test name. */
export function testName(t: Pick<TestRow, "id" | "framework" | "file">): { file: string; name: string } {
  const node = t.id.startsWith(`${t.framework}:`) ? t.id.slice(t.framework.length + 1) : t.id;
  const cut = node.indexOf("::");
  const file = t.file ?? (cut < 0 ? node : node.slice(0, cut));
  return { file, name: cut < 0 ? "(collecting the file)" : node.slice(cut + 2) };
}

/** The server takes at most this many test ids in one run. */
export const MAX_IDS = 1000;

/** A test's last result as a coloured dot and its word. */
export function StatusDot({ test }: { test: TestRow }) {
  const s = testStatus(test);
  return (
    <span className="cx-status-text">
      <span className={`cx-dot cx-dot-${s.tone}`} aria-hidden="true" />
      {s.word}
    </span>
  );
}
