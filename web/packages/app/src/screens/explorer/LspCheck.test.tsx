import { createApiClient } from "@codeithax/api-client";
import { lspWords, serverFor } from "@codeithax/ui-core/views/explorer/LspCheck.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../../App.tsx";
import { aloudAtEnd } from "../../aloud.ts";
import { openTab } from "./inspectorTabs.ts";

const DONE = { server: "basedpyright-langserver", sites: 5, looked: 4, confirmed: 2, confirmed_reads: 1, disputed: 1 };

type Answer = "done" | "missing" | "untrusted";

/** The inspector on symbol `path:area`; each check answers with the next of `answers`. */
function app(path: string, answers: Answer[]) {
  const seen: { method: string; url: URL }[] = [];
  let starts = 0;
  const jobs: Record<string, Answer> = {};
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    seen.push({ method: req.method, url });
    const json = (status: number, b: unknown) =>
      new Response(JSON.stringify(b), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    const p = url.pathname;
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, [{ id: "w1", name: "shapes", root: "/s", watch: "off" }]);
    if (p === "/api/v1/ws/w1/symbol")
      return json(200, {
        id: `py:${path}:area`,
        kind: "function",
        name: "area",
        qualname: "area",
        path,
        lang: "py",
        start_line: 3,
        end_line: 9,
        signature: null,
        docstring: null,
        parent_id: null,
        is_test: false,
        children: [],
        callers: [],
        callees: [],
      });
    if (p === "/api/v1/ws/w1/precise/lsp") {
      const answer = answers[starts++] as Answer;
      if (answer === "untrusted")
        return json(403, {
          status: 403,
          code: "untrusted_workspace",
          detail: "Starting a language server needs a trusted workspace",
          command: "codeithax trust /s",
        });
      jobs[`job${starts}`] = answer;
      return json(202, { job_id: `job${starts}` });
    }
    const job = p.match(/^\/api\/v1\/ws\/w1\/jobs\/([^/]+)(\/retry)?$/);
    if (job) {
      const id = job[1] as string;
      if (job[2]) {
        jobs[`job${++starts}`] = answers[starts - 1] as Answer;
        return json(200, { job_id: `job${starts}`, retry_of: id });
      }
      if (jobs[id] === "missing")
        return json(200, {
          id,
          state: "failed",
          result: {
            error: "basedpyright-langserver or pyright-langserver was not found: install it or add it to the project",
            cause: "environment",
          },
        });
      return json(200, { id, state: "done", result: DONE });
    }
    return json(404, { status: 404, detail: "not here" });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({
    initialEntries: [`/explorer?symbol=${encodeURIComponent(`py:${path}:area`)}`],
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { seen };
}

async function relations() {
  const user = userEvent.setup();
  const inspector = await screen.findByRole("complementary", { name: "Inspector" });
  await openTab(user, inspector, /^Relations/);
  return { user, inspector };
}

afterEach(cleanup);

describe("language server check (IDX-07, ADR-72)", () => {
  it("knows which server checks which file", () => {
    expect(serverFor("app/area.py")).toBe("basedpyright or pyright");
    expect(serverFor("web/App.TSX")).toBe("typescript-language-server");
    expect(serverFor("src/shape.hpp")).toBe("clangd");
    expect(serverFor("README.md")).toBeUndefined();
  });

  it("says what a check found, changed or stopped", () => {
    expect(lspWords(DONE)).toBe(
      "basedpyright-langserver answered for 4 of 5 calls and reads, confirmed 2 calls and 1 read; 1 guessed call is now not confirmed, and hidden unless Show calls that are not confirmed is on.",
    );
    expect(lspWords({ ...DONE, disputed: 0, confirmed: 1, confirmed_reads: 0 })).toBe(
      "basedpyright-langserver answered for 4 of 5 calls and reads, confirmed 1 call and 0 reads.",
    );
    expect(lspWords({ server: "clangd", sites: 0 })).toBe(
      "clangd had nothing to check: this code makes no calls or reads the index knows.",
    );
    expect(lspWords({ ...DONE, changed: true })).toMatch(/^The file changed since it was indexed/);
    expect(lspWords({ ...DONE, cancelled: true })).toMatch(/^The check was stopped/);
  });

  it("checks the symbol's calls, says what was confirmed and reads the symbol again", async () => {
    const { seen } = app("app/area.py", ["done"]);
    const { user, inspector } = await relations();
    expect(
      within(inspector).getByText("Uses basedpyright or pyright, the project's own or one on your PATH."),
    ).toBeTruthy();
    const reads = () => seen.filter((s) => s.url.pathname === "/api/v1/ws/w1/symbol").length;
    const before = reads();
    await user.click(within(inspector).getByRole("button", { name: "Check calls with a language server" }));
    expect((await within(inspector).findByRole("status")).textContent).toMatch(
      /^basedpyright-langserver answered for 4 of 5 calls and reads, confirmed 2 calls and 1 read;/,
    );
    const start = seen.find((s) => s.url.pathname.endsWith("/precise/lsp"));
    expect(start?.method).toBe("POST");
    expect(start?.url.searchParams.get("id")).toBe("py:app/area.py:area");
    expect(start?.url.searchParams.get("started_by")).toBe("user");
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
    expect(aloudAtEnd("job1", "lsp", "done", DONE)).toBe(""); // its own status said it
    expect(aloudAtEnd("job9", "lsp", "done", DONE)).toBe("Checking calls with a language server: finished");
    await openTab(user, inspector, /^Notes/);
    expect(aloudAtEnd("job1", "lsp", "done", DONE)).toBe("Checking calls with a language server: finished"); // gone
  });

  it("names a missing server, offers Retry, and asks for trust when the workspace is not trusted", async () => {
    app("app/area.py", ["missing", "done", "untrusted"]);
    const { user, inspector } = await relations();
    await user.click(within(inspector).getByRole("button", { name: "Check calls with a language server" }));
    expect((await within(inspector).findByRole("alert")).textContent).toContain(
      "basedpyright-langserver or pyright-langserver was not found: install it or add it to the project",
    );
    await user.click(within(inspector).getByRole("button", { name: "Retry the language server check" }));
    expect(await within(inspector).findByRole("status")).toBeTruthy();
    expect(within(inspector).queryByRole("alert")).toBeNull();
    await user.click(within(inspector).getByRole("button", { name: "Check calls with a language server" }));
    const note = await within(inspector).findByRole("note", { name: "Trust this workspace" });
    expect(note.textContent).toContain("codeithax trust /s");
    expect(within(inspector).queryByRole("button", { name: /^Retry/ })).toBeNull();
  });

  it("offers no check for a file no language server reads", async () => {
    app("docs/area.md", []);
    const { inspector } = await relations();
    expect(within(inspector).queryByRole("button", { name: "Check calls with a language server" })).toBeNull();
  });
});
