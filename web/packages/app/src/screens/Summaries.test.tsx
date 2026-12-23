import { createApiClient, type SocketLike } from "@codeithax/api-client";
import { useLive } from "@codeithax/ui-core/live.ts";
import { byOf, placeOf, type Summary } from "@codeithax/ui-core/views/Summaries.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { aloudAtEnd } from "../aloud.ts";

class FakeSocket implements SocketLike {
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  send() {}
  close() {}
  emit(msg: unknown) {
    act(() => this.onmessage?.({ data: JSON.stringify(msg) }));
  }
}

const summary = (id: string, more: Partial<Summary> = {}): Summary => ({
  id,
  path: "app/geo",
  kind: "module",
  status: "draft",
  author: "claude",
  route: "mcp",
  doc_path: "app/geo/README.md",
  created_at: "2026-12-13T07:00:00Z",
  decided_at: null,
  stale: false,
  markdown: "# Geo\n\nShapes and their areas.\n",
  doc: "# Geo\n\nOld text.\n",
  doc_changed: false,
  ...more,
});

type Seen = { method: string; url: URL; body: unknown };

/** A server holding summaries in memory; `conflict` makes accepts without force answer 409. */
/** `decided` makes the first accept find the summary discarded meanwhile (409, no longer a draft). */
const LLM = {
  route: "api_key",
  model: "claude-x",
  provider: "anthropic",
  key_stored: true,
  cli: "codeithax llm setup",
};

/** `llm` is the model setting (none by default); `write` answers a summary start: a job that saves a draft
 * of the folder, one that is stopped first, or the server's refusal. */
function setup(
  start: Summary[],
  path = "/summaries",
  opts: {
    conflict?: boolean;
    decided?: boolean;
    llm?: Record<string, unknown>;
    write?: "draft" | "stopped" | "cancelled" | "refused" | "untrusted";
    trustCommand?: string;
  } = {},
) {
  const items = [...start];
  const seen: Seen[] = [];
  const sockets: FakeSocket[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    const text = req.method === "GET" ? "" : await req.text();
    const body = text ? JSON.parse(text) : undefined;
    seen.push({ method: req.method, url, body });
    const json = (status: number, b: unknown) =>
      new Response(JSON.stringify(b), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    const p = url.pathname;
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, [{ id: "w1", name: "shapes", root: "/s", watch: "off" }]);
    if (p === "/api/v1/ws/w1/approvals") return json(200, { items: [] });
    if (p === "/api/v1/llm") return json(200, opts.llm ?? { route: null, cli: "codeithax llm setup" });
    if (p === "/api/v1/ws/w1/summaries" && req.method === "POST") {
      if (opts.write === "untrusted")
        return json(403, {
          status: 403,
          code: "untrusted_workspace",
          detail: "this workspace is not trusted",
          command: opts.trustCommand ?? "codeithax trust /s",
        });
      if (opts.write === "refused")
        return json(422, { status: 422, code: "unsupported", detail: "no API key is stored: run `codeithax llm key`" });
      return json(202, { job_id: "job1" });
    }
    if (p === "/api/v1/ws/w1/jobs/job1") {
      const folder = (seen.find((x) => x.method === "POST")?.body as { path: string } | undefined)?.path ?? "";
      if (opts.write === "cancelled") return json(200, { id: "job1", state: "cancelled", result: null });
      if (opts.write === "stopped") return json(200, { id: "job1", state: "done", result: { path: folder } });
      if (!items.some((x) => x.id === "s9"))
        items.push(summary("s9", { path: folder, doc_path: `${folder}/README.md`, author: "you", route: "api_key" }));
      return json(200, { id: "job1", state: "done", result: { path: folder, summary_id: "s9", model: "m1" } });
    }
    if (p === "/api/v1/ws/w1/summaries") {
      const status = url.searchParams.get("status");
      const list = items.filter((s) => !status || s.status === status);
      return json(200, { items: list.map(({ markdown: _m, doc: _d, doc_changed: _c, ...rest }) => rest) });
    }
    const m = p.match(/^\/api\/v1\/ws\/w1\/summaries\/([^/]+)(?:\/(accept|discard))?$/);
    if (m) {
      const i = items.findIndex((s) => s.id === m[1]);
      if (i < 0) return json(404, { status: 404, code: "not_found", detail: `no summary ${m[1]}` });
      const s = items[i] as Summary;
      if (m[2] === "accept") {
        const b = body as { force?: boolean; markdown?: string };
        if (opts.decided) {
          items[i] = { ...s, status: "discarded", decided_at: "2026-12-13T07:04:00Z", doc_changed: false };
          return json(409, { status: 409, code: "conflict", detail: `summary ${s.id} is no longer a draft` });
        }
        if (opts.conflict && !b.force) {
          // The README changed since the draft was saved: the server says so from now on.
          items[i] = { ...s, doc_changed: true };
          return json(409, {
            status: 409,
            code: "conflict",
            detail: `${s.doc_path} changed since this draft was saved`,
          });
        }
        const written = b.markdown ?? s.markdown ?? "";
        items[i] = { ...s, status: "accepted", decided_at: "2026-12-13T07:05:00Z", markdown: written, doc: written };
      } else if (m[2] === "discard") {
        items[i] = { ...s, status: "discarded", decided_at: "2026-12-13T07:05:00Z" };
      }
      return json(200, items[i]);
    }
    return json(200, { items: [], counts: { fresh: 0, stale: 0, failed: 0, skipped: 0 } });
  }) as unknown as typeof globalThis.fetch;
  const connect = () => {
    const s = new FakeSocket();
    sockets.push(s);
    queueMicrotask(() => s.onopen?.());
    return s;
  };
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} events={connect} />
    </QueryClientProvider>,
  );
  const posts = () => seen.filter((s) => s.method === "POST");
  return { seen, posts, items, history, sockets };
}

afterEach(() => {
  cleanup();
  useLive.setState({ status: "connecting", watch: {}, jobs: {} });
});

describe("Summaries screen (DOC-03, DOC-05)", () => {
  it("lists drafts, shows one against its README line by line, and accepts the user's edit", async () => {
    const user = userEvent.setup();
    const { posts, history, seen } = setup([
      summary("s1"),
      summary("s2", { path: "", doc_path: "README.md", stale: true, author: "Ann", route: null }),
      summary("s3", { status: "accepted" }),
    ]);
    const table = await screen.findByRole("table", { name: "Summaries" });
    // Drafts by default: the server is asked for drafts only.
    expect(seen.find((s) => s.url.pathname.endsWith("/summaries"))?.url.searchParams.get("status")).toBe("draft");
    expect(
      within(table)
        .getAllByRole("row")
        .slice(1)
        .map((r) => r.textContent),
    ).toEqual([
      expect.stringMatching(/^app\/geoapp\/geo\/README\.mdDraftclaude \(mcp\)/),
      expect.stringMatching(/^The projectStaleREADME\.mdDraftAnn/),
    ]);
    await user.click(within(table).getByRole("button", { name: "app/geo" }));
    expect(history.location.search).toBe("?summary=s1");
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const review = await within(inspector).findByRole("region", { name: "Summary of app/geo" });
    const diff = within(review)
      .getByRole("figure", { name: "Changes to app/geo/README.md" })
      .querySelector("pre") as HTMLElement;
    expect([...diff.children].map((l) => [l.className, l.textContent])).toEqual([
      ["", "  # Geo"],
      ["", "  "],
      ["cx-diff-del", "- Old text."],
      ["cx-diff-add", "+ Shapes and their areas."],
    ]);
    expect(within(review).getByText(/1 line added, 1 removed/)).toBeTruthy();
    // Edit, then accept the edit: the server gets the edited text.
    await user.click(within(review).getByRole("button", { name: "Edit" }));
    const box = within(review).getByRole("textbox", { name: "Draft (Markdown)" });
    await user.clear(box);
    await user.type(box, "# Geo{Enter}{Enter}Edited.");
    expect(within(review).getByText(/1 line added, 1 removed/)).toBeTruthy();
    await waitFor(() =>
      expect([...diff.children].map((l) => l.textContent)).toEqual(["  # Geo", "  ", "- Old text.", "+ Edited."]),
    );
    await user.click(within(review).getByRole("button", { name: "Accept your edit" }));
    await waitFor(() => expect(posts().at(-1)?.body).toEqual({ force: false, markdown: "# Geo\n\nEdited." }));
    expect(posts().at(-1)?.url.pathname).toBe("/api/v1/ws/w1/summaries/s1/accept");
    // Accepted: it leaves the drafts, and its review has no more actions.
    await waitFor(() => expect(within(table).queryByRole("button", { name: "app/geo" })).toBeNull());
    expect(await within(review).findByText(/^Accepted/)).toBeTruthy();
    expect(within(review).queryByRole("button", { name: /Accept/ })).toBeNull();
  });

  it("says when a draft is stale or its README changed, and replaces the README only when asked again", async () => {
    const user = userEvent.setup();
    const { posts } = setup(
      [summary("s1", { stale: true, doc_changed: true, path: "", doc_path: "README.md" })],
      "/summaries?summary=s1",
      { conflict: true },
    );
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const review = await within(inspector).findByRole("region", { name: "Summary of The project" });
    const notes = within(review)
      .getAllByRole("status")
      .map((s) => s.textContent);
    expect(notes).toEqual([
      expect.stringMatching(/^Stale: the code under the project changed/),
      expect.stringMatching(/^README\.md changed after this draft was saved/),
    ]);
    await user.click(within(review).getByRole("button", { name: "Accept" }));
    const alert = await within(review).findByRole("alert");
    expect(alert.textContent).toContain("Could not write the README. README.md changed since this draft was saved");
    expect(posts().at(-1)?.body).toEqual({ force: false });
    await user.click(within(alert).getByRole("button", { name: "Replace it anyway" }));
    await waitFor(() => expect(posts().at(-1)?.body).toEqual({ force: true }));
    expect(await within(review).findByText(/^Accepted/)).toBeTruthy();
    expect(within(review).queryByRole("alert")).toBeNull();
  });

  it("offers to replace the README once the re-read summary says it changed after loading", async () => {
    const user = userEvent.setup();
    const { posts } = setup([summary("s1")], "/summaries?summary=s1", { conflict: true });
    const review = await screen.findByRole("region", { name: "Summary of app/geo" });
    expect(within(review).queryByRole("status")).toBeNull();
    await user.click(within(review).getByRole("button", { name: "Accept" }));
    const alert = await within(review).findByRole("alert");
    const replace = await within(alert).findByRole("button", { name: "Replace it anyway" });
    expect(within(review).getByRole("status").textContent).toMatch(/^app\/geo\/README\.md changed after this draft/);
    await user.click(replace);
    await waitFor(() => expect(posts().at(-1)?.body).toEqual({ force: true }));
  });

  it("offers no replace when the draft was decided meanwhile", async () => {
    const user = userEvent.setup();
    const { posts } = setup([summary("s1", { doc_changed: true })], "/summaries?summary=s1", { decided: true });
    const review = await screen.findByRole("region", { name: "Summary of app/geo" });
    await user.click(within(review).getByRole("button", { name: "Accept" }));
    expect(await within(review).findByText(/^Discarded/)).toBeTruthy();
    expect(posts()).toHaveLength(1);
    expect(within(review).queryByRole("alert")).toBeNull();
    expect(within(review).queryByRole("button", { name: "Replace it anyway" })).toBeNull();
  });

  it("discards a draft, shows the other statuses on their tabs, and reads the list again on summary.updated", async () => {
    const user = userEvent.setup();
    const { posts, items, sockets, seen, history } = setup([summary("s1")], "/summaries?summary=s1");
    const review = await screen.findByRole("region", { name: "Summary of app/geo" });
    await user.click(within(review).getByRole("button", { name: "Discard" }));
    await waitFor(() => expect(posts().at(-1)?.url.pathname).toBe("/api/v1/ws/w1/summaries/s1/discard"));
    expect(await within(review).findByText(/^Discarded/)).toBeTruthy();
    expect(await screen.findByText(/No drafts to review/)).toBeTruthy();
    await user.click(screen.getByRole("radio", { name: "Discarded" }));
    const table = await screen.findByRole("table", { name: "Summaries" });
    expect(within(table).getByText("Discarded")).toBeTruthy();
    // The tab is in the address beside the summary shown, so Back and a reload keep it (NAV-04).
    expect(history.location.search).toBe("?summary=s1&show=discarded");
    // An agent saves a new draft: the event makes the list read again.
    await user.click(screen.getByRole("radio", { name: "Drafts" }));
    items.push(summary("s9", { path: "app/io", doc_path: "app/io/README.md" }));
    const asked = seen.length;
    await waitFor(() => expect(sockets.length).toBeGreaterThan(0));
    sockets[0]?.emit({ seq: 1, type: "summary.updated", workspace: "w1", data: { summaries: ["s9"] } });
    expect(await screen.findByRole("button", { name: "app/io" })).toBeTruthy();
    expect(seen.length).toBeGreaterThan(asked);
  });

  it("says how to set up a model when none writes summaries, or its key is missing (DOC-01)", async () => {
    setup([]);
    const write = await screen.findByRole("region", { name: "Write a summary" });
    expect(write.textContent).toContain("No model is set up to write summaries. Run codeithax llm setup in a terminal");
    expect(within(write).queryByRole("button", { name: /^Write with/ })).toBeNull();
    // With no form above, the empty list does not say to write one there.
    expect((await screen.findByText(/^No drafts to review/)).textContent).not.toContain("above");
    cleanup();
    setup([], "/summaries", { llm: LLM });
    expect(await screen.findByText(/^No drafts to review. Write one above/)).toBeTruthy();
    cleanup();
    setup([], "/summaries", { llm: { ...LLM, key_stored: false } });
    const again = await screen.findByRole("region", { name: "Write a summary" });
    expect(again.textContent).toContain("No API key is stored for the model that writes summaries.");
    expect(again.textContent).toContain("codeithax llm key --provider anthropic");
  });

  it("gives the words for the person's own agent to write the summary of the folder typed (ADR-96)", async () => {
    const user = userEvent.setup();
    setup([], "/summaries", { llm: LLM });
    const write = await screen.findByRole("region", { name: "Write a summary" });
    expect(
      await within(write).findByText(/^Use code-ithax to write a README for the project .*save_summary\.$/),
    ).toBeTruthy();
    await user.type(within(write).getByLabelText("Folder"), "app/io");
    expect(within(write).getByText(/^Use code-ithax to write a README for the folder app\/io of /)).toBeTruthy();
  });

  it("names the folder typed in those words with no model set up too (ADR-96)", async () => {
    const user = userEvent.setup();
    setup([], "/summaries", { llm: { route: null, cli: "codeithax llm setup" } });
    const write = await screen.findByRole("region", { name: "Write a summary" });
    await user.type(within(write).getByLabelText("Folder"), "app/io");
    expect(within(write).getByText(/^Use code-ithax to write a README for the folder app\/io of /)).toBeTruthy();
    expect(within(write).queryByRole("button", { name: /^Write with/ })).toBeNull();
  });

  it("writes a folder's summary with the model, says where it goes, and opens the draft (DOC-01, DOC-04)", async () => {
    const user = userEvent.setup();
    const { posts, history } = setup([], "/summaries", { llm: LLM, write: "draft" });
    const write = await screen.findByRole("region", { name: "Write a summary" });
    expect(write.textContent).toContain("and its current README to Anthropic's API.");
    await user.type(within(write).getByRole("textbox", { name: "Folder" }), "app/geo");
    await user.click(within(write).getByRole("button", { name: "Write with claude-x" }));
    await waitFor(() => expect(history.location.search).toBe("?summary=s9"));
    expect(posts()[0]?.url.pathname).toBe("/api/v1/ws/w1/summaries");
    expect(posts()[0]?.body).toEqual({ path: "app/geo" });
    expect(await screen.findByRole("region", { name: "Summary of app/geo" })).toBeTruthy();
    // The new draft is in the list too.
    const table = await screen.findByRole("table", { name: "Summaries" });
    expect(within(table).getByRole("button", { name: "app/geo" })).toBeTruthy();
  });

  it("says when writing was refused or stopped before a draft", async () => {
    const user = userEvent.setup();
    setup([], "/summaries", {
      llm: { ...LLM, route: "local", base_url: "http://127.0.0.1:11434/v1" },
      write: "refused",
    });
    const write = await screen.findByRole("region", { name: "Write a summary" });
    expect(write.textContent).toContain("to the local model at http://127.0.0.1:11434/v1.");
    await user.click(within(write).getByRole("button", { name: "Write with claude-x" }));
    expect((await within(write).findByRole("alert")).textContent).toBe(
      "Could not start the summary. no API key is stored: run `codeithax llm key`",
    );
    cleanup();
    const { history } = setup([], "/summaries", { llm: LLM, write: "stopped" });
    const stopped = await screen.findByRole("region", { name: "Write a summary" });
    await user.click(within(stopped).getByRole("button", { name: "Write with claude-x" }));
    expect((await within(stopped).findByRole("status")).textContent).toBe(
      "The summary was stopped before a draft was saved.",
    );
    expect(history.location.search).toBe("");
    cleanup();
    // Stopped from Jobs before it ran: the job ends cancelled, and says so beside its Retry.
    setup([], "/summaries", { llm: LLM, write: "cancelled" });
    const cancelled = await screen.findByRole("region", { name: "Write a summary" });
    await user.click(within(cancelled).getByRole("button", { name: "Write with claude-x" }));
    expect((await within(cancelled).findByRole("status")).textContent).toBe(
      "The summary was stopped before a draft was saved.",
    );
    expect(aloudAtEnd("job1", "summary", "cancelled")).toBe("");
    expect(aloudAtEnd("job1", "summary", "done", { summary_id: "s9" })).toBe("Writing a summary: finished");
    expect(within(cancelled).getByRole("button", { name: "Retry the summary" })).toBeTruthy();
    cleanup();
    // Code leaves the machine only from a trusted folder (ADR-18): the start is refused with the command.
    setup([], "/summaries", { llm: LLM, write: "untrusted" });
    const untrusted = await screen.findByRole("region", { name: "Write a summary" });
    await user.click(within(untrusted).getByRole("button", { name: "Write with claude-x" }));
    const note = await within(untrusted).findByRole("note", { name: "Trust this workspace" });
    expect(note.textContent).toMatch(/^Writing a summary sends what the index knows of the project to the model, so/);
    expect(note.textContent).toContain("codeithax trust /s");
    expect(within(untrusted).queryByRole("alert")).toBeNull();
    expect(within(untrusted).queryByRole("button", { name: /^Retry/ })).toBeNull();
    expect(note.textContent).toContain("Trust lets tests, builds, block runs and model requests start here.");
    cleanup();
    // `codeithax trust .` runs in the folder: the notice names the open workspace's root.
    setup([], "/summaries", { llm: LLM, write: "untrusted", trustCommand: "codeithax trust ." });
    const here = await screen.findByRole("region", { name: "Write a summary" });
    await user.click(within(here).getByRole("button", { name: "Write with claude-x" }));
    const dot = await within(here).findByRole("note", { name: "Trust this workspace" });
    expect(dot.textContent).toContain("go to /s, run this");
  });

  it("says when a summary is gone, and when there is no README yet", async () => {
    setup([summary("s1", { doc: null })], "/summaries?summary=nope");
    expect(await screen.findByText("This summary is gone.")).toBeTruthy();
    cleanup();
    setup([summary("s1", { doc: null })], "/summaries?summary=s1");
    expect(await screen.findByText(/app\/geo\/README\.md does not exist yet: every line is new\./)).toBeTruthy();
  });

  it("names the place and the writer in words", () => {
    expect(placeOf({ path: "" })).toBe("The project");
    expect(placeOf({ path: "app" })).toBe("app");
    expect(byOf({ author: "claude", route: "mcp" })).toBe("claude (mcp)");
    expect(byOf({ author: null, route: null })).toBe("unknown");
  });
});
