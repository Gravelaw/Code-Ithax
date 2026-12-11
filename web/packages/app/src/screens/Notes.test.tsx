import { createApiClient } from "@codeithax/api-client";
import { focusManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { ApiContext } from "../api.tsx";
import { type Note, parseTags, SymbolNotes } from "./notes/NoteParts.tsx";

const note = (id: string, over: Partial<Note> = {}): Note => ({
  id,
  body: `Note ${id}\nmore lines`,
  tags: [],
  status: "open",
  visibility: "shared",
  author: "Ann",
  author_kind: "human",
  created_at: "2026-12-11T09:00:00+00:00",
  updated_at: "2026-12-11T09:00:00+00:00",
  anchor_symbol: "py:app/a.py:Shape.area",
  anchor_state: "attached",
  ...over,
});

type Seen = { method: string; url: URL; body: unknown };

/** A server holding notes in memory, so writes show up in the next read. */
function server(start: Note[]) {
  const notes = [...start];
  let sharing = false;
  // Ids whose single-note read fails with a server error.
  const broken = new Set<string>();
  const seen: Seen[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    const text = req.method === "GET" ? "" : await req.text();
    const body = text ? JSON.parse(text) : undefined;
    seen.push({ method: req.method, url, body });
    const json = (status: number, b: unknown) =>
      new Response(status === 204 ? null : JSON.stringify(b), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    const p = url.pathname;
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, [{ id: "w1", name: "shapes", root: "/s", watch: "off" }]);
    if (p === "/api/v1/ws/w1/notes/sharing") {
      if (req.method === "PUT") sharing = Boolean(body?.enabled);
      return json(200, { enabled: sharing });
    }
    if (p === "/api/v1/ws/w1/symbols") {
      const all = [
        { id: "py:app/a.py:Shape.area", kind: "method", name: "area", qualname: "Shape.area", path: "app/a.py" },
        {
          id: "py:app/a.py:Shape.perimeter",
          kind: "method",
          name: "perimeter",
          qualname: "Shape.perimeter",
          path: "app/a.py",
        },
      ];
      const q = url.searchParams.get("q") ?? "";
      const items = all
        .filter((x) => x.qualname.includes(q))
        .map((x) => ({
          ...x,
          lang: "py",
          start_line: 1,
          end_line: 2,
          signature: null,
          docstring: null,
          parent_id: null,
          is_test: false,
        }));
      return json(200, { items, total: items.length });
    }
    if (p === "/api/v1/ws/w1/notes/sync")
      return json(200, { enabled: true, read: 2, written: 1, deleted: 1, skipped: 0 });
    if (p === "/api/v1/ws/w1/notes" && req.method === "POST") {
      const n = note(`n${notes.length + 1}`, {
        body: body.body,
        tags: body.tags,
        author: body.author || null,
        anchor_symbol: body.symbol_id,
      });
      notes.unshift(n);
      return json(201, n);
    }
    if (p === "/api/v1/ws/w1/notes") {
      const q = url.searchParams;
      const items = notes.filter(
        (n) =>
          (!q.get("id") || n.anchor_symbol === q.get("id")) &&
          (!q.get("status") || n.status === q.get("status")) &&
          (!q.get("state") || n.anchor_state === q.get("state")) &&
          (!q.get("tag") || n.tags.includes(q.get("tag") ?? "")),
      );
      return json(200, { items, total: items.length });
    }
    const id = p.split("/").at(-1) ?? "";
    if (req.method === "GET" && broken.has(id)) return json(500, { status: 500, detail: "disk full" });
    const i = notes.findIndex((n) => n.id === id);
    if (i < 0) return json(404, { status: 404, detail: `no note ${id}` });
    if (req.method === "DELETE") {
      notes.splice(i, 1);
      return json(204, null);
    }
    if (req.method === "PATCH") {
      const { symbol_id, ...rest } = body as { symbol_id?: string };
      notes[i] = { ...(notes[i] as Note), ...rest };
      // A move puts the note on the whole new symbol and ends its review, as the server does.
      if (symbol_id)
        notes[i] = {
          ...(notes[i] as Note),
          anchor_symbol: symbol_id,
          anchor_state: "attached",
          block_path: null,
          block_lines: null,
        };
    }
    return json(200, notes[i]);
  }) as unknown as typeof globalThis.fetch;
  return { fetch, seen, notes, broken };
}

function app(start: Note[], path = "/notes") {
  const s = server(start);
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch: s.fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { ...s, history };
}

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("notes", () => {
  it("lists open notes, filters them, and resolves, reopens and deletes the selected one (NOTE-01, NOTE-06)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app([
      note("n1", { tags: ["todo"] }),
      note("n2", { anchor_state: "needs_review" }),
      note("n3", { status: "resolved" }),
    ]);
    const list = await screen.findByRole("list", { name: "Notes" });
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(2));
    expect(within(list).getByRole("button", { name: /Note n2.*Needs review/ })).toBeTruthy();
    // Only the first line of a note is listed.
    expect(list.textContent).not.toContain("more lines");
    await user.click(screen.getByRole("button", { name: "Needs review only" }));
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(1));
    expect(seen.at(-1)?.url.searchParams.get("state")).toBe("needs_review");
    await user.click(screen.getByRole("button", { name: "Needs review only" }));
    await user.type(screen.getByRole("textbox", { name: "Tag" }), "todo");
    await user.type(screen.getByRole("textbox", { name: "Author" }), "Ann");
    await user.click(screen.getByRole("button", { name: "Filter" }));
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(1));
    const asked = seen.filter((s) => s.url.pathname.endsWith("/notes")).at(-1)?.url.searchParams;
    expect([asked?.get("status"), asked?.get("tag"), asked?.get("author"), asked?.get("prefix")]).toEqual([
      "open",
      "todo",
      "Ann",
      null,
    ]);
    await user.click(within(list).getByRole("button", { name: /Note n1/ }));
    expect(history.location.search).toContain("note=n1");
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const card = await within(inspector).findByRole("article", { name: "Note by Ann" });
    expect(card.textContent).toContain("Note n1\nmore lines");
    expect(card.textContent).toContain("On Shape.area");
    await user.click(within(card).getByRole("button", { name: "Resolve" }));
    await waitFor(() => expect(seen.find((x) => x.method === "PATCH")?.body).toEqual({ status: "resolved" }));
    // A resolved note leaves the Open list but stays in the inspector.
    expect(await within(inspector).findByRole("button", { name: "Reopen" })).toBeTruthy();
    await user.click(within(inspector).getByRole("button", { name: "Delete" }));
    await user.click(within(inspector).getByRole("button", { name: "Keep it" }));
    expect(seen.some((s) => s.method === "DELETE")).toBe(false);
    await user.click(within(inspector).getByRole("button", { name: "Delete" }));
    await user.click(within(inspector).getByRole("button", { name: "Delete this note for good" }));
    await waitFor(() => expect(seen.some((s) => s.method === "DELETE" && s.url.pathname.endsWith("/n1"))).toBe(true));
    // The deleted note leaves the inspector and the address.
    await waitFor(() => expect(within(inspector).queryByRole("article")).toBeNull());
    expect(history.location.search).not.toContain("note=");
    expect(within(inspector).getByText(/Select a note to read it/)).toBeTruthy();
    await user.click(screen.getByRole("radio", { name: "All" }));
    await waitFor(() => expect(within(list).queryByRole("button", { name: /Note n1/ })).toBeNull());
  });

  it("drops a note from the inspector once it is deleted elsewhere", async () => {
    // n3 is resolved, so the Open list leaves it out and the inspector reads it on its own.
    const { notes } = app([note("n1"), note("n3", { status: "resolved" })], "/notes?note=n3");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByRole("button", { name: "Reopen" })).toBeTruthy();
    notes.splice(
      notes.findIndex((n) => n.id === "n3"),
      1,
    );
    // Read again (as on returning to the window): the note is gone, so its last copy is not shown.
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await waitFor(() => expect(within(inspector).queryByRole("article")).toBeNull());
    focusManager.setFocused(undefined);
  });

  it("keeps a note on screen when reading it again fails for another reason, and says so", async () => {
    const { broken } = app([note("n1"), note("n3", { status: "resolved" })], "/notes?note=n3");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByRole("button", { name: "Reopen" })).toBeTruthy();
    broken.add("n3");
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    expect((await within(inspector).findByRole("alert")).textContent).toMatch(
      /Could not read this note again\. disk full/,
    );
    expect(within(inspector).getByRole("button", { name: "Reopen" })).toBeTruthy();
    focusManager.setFocused(undefined);
  });

  it("shows a note that needs review with its banner, and opens its symbol on the graph", async () => {
    const user = userEvent.setup();
    const { history } = app([note("n2", { anchor_state: "needs_review" })], "/notes?note=n2");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect((await within(inspector).findByRole("status")).textContent).toContain("Needs review");
    await user.click(within(inspector).getByRole("button", { name: "Show on graph" }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(history.location.search).toContain("py%3Aapp%2Fa.py%3AShape.area");
  });

  it("moves a note to another symbol, and shows the block a note is on (NOTE-01, ADR-49)", async () => {
    const user = userEvent.setup();
    const { seen } = app(
      [note("n1", { anchor_state: "needs_review", block_path: "if[2]/for[1]", block_lines: [12, 15] })],
      "/notes?note=n1",
    );
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const card = await within(inspector).findByRole("article");
    expect(card.textContent).toContain("On the block if[2]/for[1], lines 12 to 15");
    await user.click(within(card).getByRole("button", { name: "Move" }));
    const move = within(inspector).getByRole("region", { name: "Move this note" });
    await user.type(within(move).getByRole("textbox", { name: "Move to the symbol named" }), "Shape{Enter}");
    // The symbol it is on now is not offered.
    const choices = await within(move).findByRole("list", { name: "Symbols to move to" });
    expect(
      within(choices)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["fn Shape.perimeter app/a.py"]);
    await user.click(within(choices).getByRole("button"));
    await waitFor(() =>
      expect(seen.find((x) => x.method === "PATCH")?.body).toEqual({ symbol_id: "py:app/a.py:Shape.perimeter" }),
    );
    // Back on the note, now on its new symbol.
    expect(await within(inspector).findByText("Shape.perimeter")).toBeTruthy();
  });

  it("turns sharing through git on and reads the note files", async () => {
    const user = userEvent.setup();
    const { seen } = app([]);
    expect(await screen.findByText("No notes match. Add one from a symbol's Notes tab in the Explorer.")).toBeTruthy();
    const box = await screen.findByRole("checkbox", { name: /Share notes through git/ });
    await waitFor(() => expect((box as HTMLInputElement).disabled).toBe(false));
    expect(screen.queryByRole("button", { name: "Read note files now" })).toBeNull();
    await user.click(box);
    await waitFor(() =>
      expect(seen.some((s) => s.method === "PUT" && s.body && (s.body as { enabled: boolean }).enabled)).toBe(true),
    );
    await user.click(await screen.findByRole("button", { name: "Read note files now" }));
    expect(await screen.findByText("Read 2, wrote 1, deleted 1 whose file was removed.")).toBeTruthy();
  });

  it("adds, edits and lists a symbol's notes from its Notes tab, signed with a remembered name", async () => {
    const user = userEvent.setup();
    const s = server([note("n1", { anchor_symbol: "py:app/b.py:other" })]);
    const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch: s.fetch });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ApiContext.Provider value={api}>
          <SymbolNotes ws="w1" id="py:app/a.py:Shape.area" />
        </ApiContext.Provider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("No notes on this symbol yet.")).toBeTruthy();
    const form = screen.getByRole("form", { name: "Add note" });
    expect((within(form).getByRole("button", { name: "Add note" }) as HTMLButtonElement).disabled).toBe(true);
    await user.type(within(form).getByRole("textbox", { name: "Note (Markdown)" }), "Check the **units**");
    await user.type(within(form).getByRole("textbox", { name: "Tags, separated by commas" }), "todo, units, todo");
    await user.type(within(form).getByRole("textbox", { name: "Your name, shown on the note" }), "Bo");
    await user.click(within(form).getByRole("button", { name: "Add note" }));
    const added = await screen.findByRole("article", { name: "Note by Bo" });
    expect(s.seen.find((x) => x.method === "POST")?.body).toEqual({
      symbol_id: "py:app/a.py:Shape.area",
      body: "Check the **units**",
      tags: ["todo", "units"],
      author: "Bo",
    });
    // The form is empty again and remembers the name.
    const again = screen.getByRole("form", { name: "Add note" });
    expect((within(again).getByRole("textbox", { name: "Note (Markdown)" }) as HTMLTextAreaElement).value).toBe("");
    expect(
      (within(again).getByRole("textbox", { name: "Your name, shown on the note" }) as HTMLInputElement).value,
    ).toBe("Bo");
    await user.click(within(added).getByRole("button", { name: "Edit" }));
    const edit = screen.getByRole("form", { name: "Save note" });
    expect(within(edit).queryByRole("textbox", { name: /Your name/ })).toBeNull();
    const text = within(edit).getByRole("textbox", { name: "Note (Markdown)" });
    await user.clear(text);
    await user.type(text, "Checked");
    await user.click(within(edit).getByRole("button", { name: "Save note" }));
    expect(await screen.findByText("Checked")).toBeTruthy();
    expect(s.seen.find((x) => x.method === "PATCH")?.body).toEqual({ body: "Checked", tags: ["todo", "units"] });
  });

  it("splits tags on commas and drops empty ones and repeats", () => {
    expect(parseTags(" a, b,,a ,  ")).toEqual(["a", "b"]);
    expect(parseTags("")).toEqual([]);
  });
});
