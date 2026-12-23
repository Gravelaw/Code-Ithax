import { QueryClient } from "@tanstack/react-query";
import { expect, it } from "vitest";
import { applyEvent } from "./live.ts";
import { all, outdated, SHARED } from "./queries.ts";

const event = (type: string, data: Record<string, unknown> = {}) => ({
  seq: 1,
  at: "2026-12-23T00:00:00Z",
  type,
  workspace: "w1",
  data,
});

it.each([
  ["index.updated", "index"],
  ["job.done", "job"],
] as const)("%s puts that workspace's answers out of date, and no other's", (type, when) => {
  const client = new QueryClient();
  const names = outdated(when).filter((n) => !SHARED.has(n));
  for (const n of names) for (const ws of ["w1", "w2"]) client.setQueryData([n, ws, "x"], {});
  applyEvent(client, event(type, { id: "j1", type: "tests.run" }));
  const old = (ws: string) => names.filter((n) => client.getQueryState([n, ws, "x"])?.isInvalidated);
  expect(old("w1")).toEqual(names);
  expect(old("w2")).toEqual([]);
});

it("names one workspace's answers, or all of a shared name", () => {
  expect(all("notes", "w1")).toEqual({ queryKey: ["notes", "w1"] });
  expect(all("workspaces", "w1")).toEqual({ queryKey: ["workspaces"] });
  expect(all("notes")).toEqual({ queryKey: ["notes"] });
});
