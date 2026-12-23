import { useState } from "react";
import { Button } from "react-aria-components";
import { useWorkspace } from "../workspace.ts";

/** A request to paste into the person's own coding agent, which does the work through Code-Ithax's MCP tools
 * and saves it here (ADR-96): the way to use a Claude or other plan, since the agent is signed in to it and
 * Code-Ithax never is. `ask` gives the words for the open folder. */
export function AskAgent({ ask, saves }: { ask: (root: string) => string; saves: string }) {
  const { workspace } = useWorkspace();
  const [copied, setCopied] = useState<string>();
  if (!workspace) return null;
  const words = ask(workspace.root);
  return (
    <details className="cx-ask-agent">
      <summary>Use the plan of your own agent, such as Claude Code</summary>
      <p className="cx-faint">
        Paste this into an agent that is connected to Code-Ithax. It works on your plan with that agent, without an API
        key here. {saves}
      </p>
      <div className="cx-trust-command">
        <code>{words}</code>
        <Button
          className="cx-button"
          onPress={() =>
            navigator.clipboard.writeText(words).then(
              () => setCopied(words),
              () => setCopied(undefined), // no clipboard access: the words stay on screen to select
            )
          }
        >
          {copied === words ? "Copied" : "Copy"}
        </Button>
      </div>
      <p className="cx-faint">
        Not connected yet? For Claude Code, run{" "}
        <code className="cx-mono">claude mcp add --transport stdio code-ithax -- codeithax mcp</code> once in a
        terminal.
      </p>
    </details>
  );
}
