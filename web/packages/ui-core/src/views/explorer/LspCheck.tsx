import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { JobRetry } from "../JobRetry.tsx";
import { useJobRun } from "../jobs.ts";
import { TrustNotice } from "../TrustNotice.tsx";
import { num, plural } from "../words.ts";

// The files a language server is asked about (precise/lsp.py SUFFIXES), and the servers it looks for.
const SERVERS: [string[], string][] = [
  [[".py", ".pyi"], "basedpyright or pyright"],
  [[".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"], "typescript-language-server"],
  [[".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"], "clangd"],
];

/** The language servers that check calls in `path`, or undefined when none is used for the file. */
export function serverFor(path: string): string | undefined {
  const lower = path.toLowerCase();
  return SERVERS.find(([suffixes]) => suffixes.some((s) => lower.endsWith(s)))?.[1];
}

/** What a finished `lsp` job did for one symbol (LspReport in index/upgrade.py). */
export function lspWords(done: Record<string, unknown>): string {
  const n = (k: string) => (typeof done[k] === "number" ? (done[k] as number) : 0);
  const server = typeof done.server === "string" && done.server ? done.server : "The language server";
  if (done.cancelled) return "The check was stopped before it recorded anything.";
  if (done.changed)
    return "The file changed since it was indexed, so nothing was recorded. Try again after it is indexed.";
  if (n("sites") === 0) return `${server} had nothing to check: this code makes no calls or reads the index knows.`;
  const parts = [
    `${server} answered for ${num(n("looked"))} of ${plural(n("sites"), "call or read", "calls and reads")}`,
  ];
  parts.push(
    `confirmed ${plural(n("confirmed"), "call", "calls")} and ${plural(n("confirmed_reads"), "read", "reads")}`,
  );
  const disputed = n("disputed");
  const tail =
    disputed > 0
      ? `; ${plural(disputed, "guessed call is", "guessed calls are")} now not confirmed, and hidden unless Show calls that are not confirmed is on`
      : "";
  return `${parts.join(", ")}${tail}.`;
}

/** Asks the file's language server where this symbol's calls and reads go (POST /precise/lsp, IDX-07,
 * ADR-72). Confirmed ones become high confidence; the Relations, References and graph read them again. */
export function LspCheck({ ws, id, path }: { ws: string; id: string; path: string }) {
  const api = useApi();
  const server = serverFor(path);
  const check = useJobRun(
    ws,
    async () =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/precise/lsp", {
            params: { path: { ws }, query: { id, started_by: "user" } },
          })
        ).data,
      ),
    "language server check",
    ["symbol", "references", "calls", "focus", "modules", "tests-for"],
    undefined,
    (end) => end.state === "done" && Boolean(end.result),
  );
  if (!server) return null;
  const done = check.job?.state === "done" ? (check.job.result as Record<string, unknown> | null) : undefined;
  return (
    <section className="cx-lsp-check" aria-label="Language server check">
      <div className="cx-actions-stack">
        <Button className="cx-button" onPress={check.run} isDisabled={check.running}>
          {check.running ? "Checking with the language server" : "Check calls with a language server"}
        </Button>
        <span className="cx-faint">Uses {server}, the project's own or one on your PATH.</span>
      </div>
      {done && (
        <p className="cx-faint" role="status">
          {lspWords(done)}
        </p>
      )}
      {check.untrusted ? (
        <TrustNotice command={check.untrusted} what="A language server" />
      ) : (
        check.error && (
          <p className="cx-empty" role="alert">
            {check.error}
          </p>
        )
      )}
      {!check.untrusted && <JobRetry run={check} />}
    </section>
  );
}
