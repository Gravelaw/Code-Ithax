import type { components } from "@codeithax/api-client";

export type Entry = components["schemas"]["EntryOut"];

/** An entry point's kind in words, for one of them. */
export const ENTRY_WORD: Record<string, string> = { main: "main", cli: "command", route: "route", test: "test" };

/** One symbol can be several entry points (two routes on one view), each declared at its own line. */
export const entryKey = (e: Entry) =>
  `${e.id}|${e.declared_at ? `${e.declared_at.path}:${e.declared_at.line}` : ""}|${e.detail ?? ""}`;
