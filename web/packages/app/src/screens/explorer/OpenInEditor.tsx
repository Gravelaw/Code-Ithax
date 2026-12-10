import { ApiError } from "@codeithax/api-client";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button, Dialog, DialogTrigger, Popover } from "react-aria-components";
import { must, useApi } from "../../api.tsx";

/** The hint for setting a command: only the CLI writes it, never the browser (ADR-30). */
export const SET_HINT = "codeithax editor set -- PROGRAM ARGS";

/** A command as the person would type it, quoting arguments that hold spaces. */
export function showCommand(argv: string[]): string {
  return argv.map((a) => (/\s/.test(a) ? `"${a}"` : a)).join(" ");
}

/** What to open: a symbol by its id, or an indexed file by its path (at its first line). */
export type EditorTarget = { id: string } | { path: string };

/** "Open in editor" (NAV-03, Screens.md: a secondary button in the inspector header, for a symbol or a
 * file). The browser opens VS Code and JetBrains through their links; the person's own command runs on
 * the server, which only reads it (ADR-30), so this shows it and how to set it, never a field to edit it. */
export function OpenInEditor({ ws, target }: { ws: string; target: EditorTarget }) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const query = "id" in target ? { id: target.id } : { path: target.path };
  const links = useQuery({
    queryKey: ["editor", ws, query],
    enabled: open,
    queryFn: async () => must((await api.GET("/api/v1/ws/{ws}/editor", { params: { path: { ws }, query } })).data),
  });
  const command = useQuery({
    queryKey: ["editor-command"],
    enabled: open && Boolean(links.data?.command),
    queryFn: async () => must((await api.GET("/api/v1/settings/editor")).data),
  });
  const run = useMutation({
    mutationFn: async () =>
      must((await api.POST("/api/v1/ws/{ws}/editor/open", { params: { path: { ws }, query } })).data),
  });
  const failure =
    run.error instanceof ApiError
      ? (run.error.problem.detail ?? "Could not start the editor.")
      : run.error
        ? "Could not start the editor."
        : undefined;
  return (
    <DialogTrigger
      isOpen={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) run.reset();
      }}
    >
      <Button className="cx-button">Open in editor</Button>
      <Popover className="cx-popover" placement="bottom end">
        <Dialog className="cx-popover-body" aria-label="Open in editor">
          {links.isError ? (
            <p className="cx-empty">
              {links.error instanceof ApiError && links.error.problem.status === 404
                ? "id" in target
                  ? "This symbol is not in the index any more. Search again."
                  : "This file is not in the index any more. Re-index to check."
                : "Could not get the editor links. Reload to try again."}
            </p>
          ) : !links.data ? (
            <p className="cx-empty">Loading.</p>
          ) : (
            <>
              <p className="cx-faint cx-mono">
                {links.data.path}:{links.data.line}
              </p>
              {links.data.links.vscode && (
                <a className="cx-button" href={links.data.links.vscode}>
                  VS Code
                </a>
              )}
              {links.data.links.jetbrains && (
                <a className="cx-button" href={links.data.links.jetbrains}>
                  JetBrains IDE
                </a>
              )}
              {links.data.command ? (
                <>
                  <Button className="cx-button" isDisabled={run.isPending} onPress={() => run.mutate()}>
                    Your command
                  </Button>
                  {command.data ? (
                    <code className="cx-faint">{showCommand(command.data.command)}</code>
                  ) : command.isError ? (
                    <p className="cx-empty">Could not read your editor command.</p>
                  ) : null}
                  {run.isSuccess && <p className="cx-faint">Started.</p>}
                  {failure && <p className="cx-empty">{failure}</p>}
                </>
              ) : (
                <p className="cx-faint">
                  To use another editor, set its command in a terminal: <code>{SET_HINT}</code>
                </p>
              )}
            </>
          )}
        </Dialog>
      </Popover>
    </DialogTrigger>
  );
}
