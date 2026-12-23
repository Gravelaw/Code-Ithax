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

/** What to open: a symbol by its id, or an indexed file by its path (at its first line). A symbol
 * target may name its file too, opened when the index does not hold the symbol (a test's id is
 * built from its node id, which an inherited test method has no symbol for). */
export type EditorTarget = { id: string; path?: string } | { path: string };

/** "Open in editor" (NAV-03, Screens.md: a secondary button in the inspector header, for a symbol or a
 * file). The browser opens VS Code and JetBrains through their links; the person's own command runs on
 * the server, which only reads it (ADR-30), so this shows it and how to set it, never a field to edit it. */
export function OpenInEditor({ ws, target }: { ws: string; target: EditorTarget }) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const first = "id" in target ? { id: target.id } : { path: target.path };
  const fallback = "id" in target && target.path ? { path: target.path } : undefined;
  const links = useQuery({
    queryKey: ["editor", ws, first, fallback],
    enabled: open,
    queryFn: async () => {
      const get = async (query: { id: string } | { path: string }) => ({
        query,
        data: must((await api.GET("/api/v1/ws/{ws}/editor", { params: { path: { ws }, query } })).data),
      });
      try {
        return await get(first);
      } catch (e) {
        if (fallback && e instanceof ApiError && e.problem.status === 404) {
          try {
            return await get(fallback);
          } catch (again) {
            // The file was asked for last, so a 404 now means the file is gone too.
            throw again instanceof ApiError ? Object.assign(again, { askedFor: "path" }) : again;
          }
        }
        throw e;
      }
    },
  });
  // Opening uses whichever target the links came from.
  const query = links.data?.query ?? first;
  const command = useQuery({
    queryKey: ["editor-command"],
    enabled: open && Boolean(links.data?.data.command),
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
                ? "id" in target && (links.error as ApiError & { askedFor?: string }).askedFor !== "path"
                  ? "This symbol is not in the index any more. Search again."
                  : "This file is not in the index any more. Re-index to check."
                : "Could not get the editor links. Reload to try again."}
            </p>
          ) : !links.data ? (
            <p className="cx-empty cx-wait">Loading.</p>
          ) : (
            <>
              <p className="cx-faint cx-mono">
                {links.data.data.path}:{links.data.data.line}
              </p>
              {links.data.data.links.vscode && (
                <a className="cx-button" href={links.data.data.links.vscode}>
                  VS Code
                </a>
              )}
              {links.data.data.links.jetbrains && (
                <a className="cx-button" href={links.data.data.links.jetbrains}>
                  JetBrains IDE
                </a>
              )}
              {links.data.data.command ? (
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
