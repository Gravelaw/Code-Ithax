import { ApiError } from "@codeithax/api-client";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "react-aria-components";
import { useWorkspace } from "../workspace.ts";

/** The `codeithax trust` command an `untrusted_workspace` refusal names, if `error` is one (ADR-18). */
export function untrustedCommand(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || error.problem.code !== "untrusted_workspace") return undefined;
  const command = (error.problem as { command?: unknown }).command;
  return typeof command === "string" ? command : "codeithax trust <project folder>";
}

/** The command for a folder, as the server words it (services/workspaces.py `trust_command`): a Windows
 * path always in double quotes (a trailing backslash doubled), or, when it holds `%`, `$`, a backtick or `"`
 * (which shells expand inside quotes), `codeithax trust .` to run in the folder; any other path as POSIX
 * `shlex.quote` does. */
export function trustCommandFor(root: string): string {
  if (/^[A-Za-z]:[\\/]|^\\\\/.test(root))
    return /[%$`"]/.test(root) ? "codeithax trust ." : `codeithax trust "${root.replace(/\\$/, "\\\\")}"`;
  if (/^[\w@%+=:,./-]+$/.test(root)) return `codeithax trust ${root}`;
  return `codeithax trust '${root.replace(/'/g, "'\"'\"'")}'`;
}

/** How to trust the workspace, where something that runs project code was refused or cannot start. Only
 * the CLI grants trust (ADR-18), so this shows the command with a Copy button and checks again after. */
export function TrustNotice({
  command,
  what,
  folder,
  because = "runs the project's own code",
}: {
  command: string;
  what: string;
  folder?: string;
  /** Why trust is asked for, after `what` (ADR-18): running project code, or sending it to a model. */
  because?: string;
}) {
  const client = useQueryClient();
  // `codeithax trust .` runs in the folder: name it, from the open workspace when the caller did not.
  const { workspace } = useWorkspace(folder === undefined);
  const where = folder ?? workspace?.root;
  const [copied, setCopied] = useState(false);
  return (
    <div className="cx-trust" role="note" aria-label="Trust this workspace">
      <p>
        {what} {because}, so Code-Ithax first needs you to trust this folder.{" "}
        {command.endsWith(" .") && where ? (
          <>
            In a terminal on this computer, go to <code className="cx-mono">{where}</code>, run this, then try again:
          </>
        ) : (
          "Run this in a terminal on this computer, then try again:"
        )}
      </p>
      <div className="cx-trust-command">
        <code className="cx-mono">{command}</code>
        <Button
          className="cx-button"
          onPress={() =>
            navigator.clipboard.writeText(command).then(
              () => setCopied(true),
              () => setCopied(false), // no clipboard access: the command stays on screen to select
            )
          }
        >
          {copied ? "Copied" : "Copy"}
        </Button>
        <Button className="cx-button" onPress={() => client.invalidateQueries({ queryKey: ["workspaces"] })}>
          Check again
        </Button>
      </div>
      <p className="cx-faint">
        Trust lets tests, builds, block runs and model requests start here. Indexing never needs it.
      </p>
    </div>
  );
}
