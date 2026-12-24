import { createApiClient } from "@codeithax/api-client";
import { ApiContext } from "@codeithax/ui-core/api.tsx";
import { Announcer } from "@codeithax/ui-core/views/Announcer.tsx";
import { noteMatches } from "@codeithax/ui-core/views/Notes.tsx";
import { type Note, parseTags, plainLine, SymbolNotes, symbolName } from "@codeithax/ui-core/views/notes/NoteParts.tsx";
import { focusManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { aloud } from "../aloud.ts";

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
let gitIgnores = false;
afterEach(() => {
  gitIgnores = false;
});

function server(start: Note[]) {
  const notes = [...start];
  let sharing = false;
  // Ids whose single-note read fails with a server error.
  const broken = new Set<string>();
  // Ids whose next write fails with a server error.
  const failWrite = new Set<string>();
  // When set, PATCHes wait until it settles.
  const hold: { gate?: Promise<void> } = {};
  // The inner blocks of Shape.area, as the server reads them now.
  const blocks = [
    { path: "for[1]", kind: "for", start_line: 4, end_line: 6 },
    { path: "for[1]/if[1]", kind: "if", start_line: 5, end_line: 5 },
  ];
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
      return json(200, { enabled: sharing, ...(gitIgnores ? { ignored: true } : {}) });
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
    if (p === "/api/v1/ws/w1/symbol/blocks") {
      const id = url.searchParams.get("id");
      if (id !== "py:app/a.py:Shape.area") return json(404, { status: 404, detail: "no symbol" });
      return json(200, { symbol_id: id, items: blocks });
    }
    if (p === "/api/v1/ws/w1/notes/sync")
      return json(200, { enabled: true, read: 2, written: 1, deleted: 1, skipped: 0 });
    if (p === "/api/v1/ws/w1/notes" && req.method === "POST") {
      // An id ending in a block path puts the note on that block of the symbol (ADR-49).
      const cut = body.symbol_id.lastIndexOf(":");
      const [qual, ...blockPath] = body.symbol_id.slice(cut + 1).split("/");
      const n = note(`n${notes.length + 1}`, {
        body: body.body,
        tags: body.tags,
        author: body.author || null,
        anchor_symbol: body.symbol_id.slice(0, cut + 1) + qual,
        block_path: blockPath.length ? blockPath.join("/") : null,
        block_lines: blockPath.length ? [4, 6] : null,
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
      // limit=0 asks only for the total.
      return json(200, { items: q.get("limit") === "0" ? [] : items, total: items.length });
    }
    const id = p.split("/").at(-1) ?? "";
    if (req.method === "GET" && broken.has(id)) return json(500, { status: 500, detail: "disk full" });
    const i = notes.findIndex((n) => n.id === id);
    if (i < 0) return json(404, { status: 404, detail: `no note ${id}` });
    if (req.method === "DELETE") {
      notes.splice(i, 1);
      return json(204, null);
    }
    if (req.method === "PATCH") await hold.gate;
    if (req.method === "PATCH" && failWrite.delete(id)) return json(500, { status: 500, detail: "disk full" });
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
  return { fetch, seen, notes, broken, failWrite, blocks, hold };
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

describe("note lines", () => {
  it("shows a note's first line without its Markdown marks, and leaves names and sums alone", () => {
    expect(plainLine("## **Why** it _waits_ on `lock`\nmore")).toBe("Why it _waits_ on lock");
    expect(plainLine("- see [the ADR](docs/a.md) and *this*")).toBe("see the ADR and this");
    expect(plainLine("__init__ calls a * b * c in **kwargs")).toBe("__init__ calls a * b * c in **kwargs");
    expect(plainLine("Returns x**2 + y**2, not `a**b**c`")).toBe("Returns x**2 + y**2, not a**b**c");
    expect(plainLine("handlers[name](event) is **called `f[i](x)` twice**")).toBe(
      "handlers[name](event) is called f[i](x) twice",
    );
  });

  it("names a file's own code by the file", () => {
    expect(symbolName("py:src/app/impact.py:<module>")).toBe("impact.py");
    expect(symbolName("py:app/a.py:Shape.area")).toBe("Shape.area");
    expect(symbolName("cpp:a.cc:ns::f")).toBe("ns::f");
  });
});

describe("notes", () => {
  it("lists what the address says, and picking a note keeps it (NAV-04)", async () => {
    const user = userEvent.setup();
    const { history } = app(
      [note("n1", { status: "resolved" }), note("n2", { status: "resolved" }), note("n3")],
      "/notes?show=resolved&find=n2",
    );
    await user.click(await screen.findByRole("button", { name: /Note n2/ }));
    expect(screen.queryByRole("button", { name: /Note n1/ })).toBeNull();
    expect((screen.getByRole("searchbox", { name: "Search notes" }) as HTMLInputElement).value).toBe("n2");
    expect(history.location.search).toBe("?show=resolved&find=n2&note=n2");
  });

  it("lists open notes, filters them, and resolves, reopens and deletes the selected one (NOTE-01, NOTE-06)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app([
      note("n1", { tags: ["todo"] }),
      note("n2", { anchor_state: "needs_review" }),
      note("n3", { status: "resolved" }),
    ]);
    const list = await screen.findByRole("list", { name: "Notes" });
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(2));
    // Each tab says how many notes it holds.
    const group = screen.getByRole("radiogroup", { name: "Show" });
    await waitFor(() => expect(group.textContent).toBe("Open 2Needs review 1Resolved 1All 3"));
    // A card shows the first line, then symbol, place, author, when and sharing.
    const n2 = within(list).getByRole("button", { name: /Note n2.*Needs review/ });
    expect(n2.textContent).toContain("Shape.area");
    expect(n2.textContent).toContain("app/a.py");
    expect(n2.textContent).toContain("Ann");
    expect(n2.textContent).toContain("Shared");
    expect(n2.querySelector("time")?.getAttribute("datetime")).toBe("2026-12-11T09:00:00+00:00");
    // Only the first line of a note is listed.
    expect(list.textContent).not.toContain("more lines");
    await user.click(screen.getByRole("radio", { name: /Needs review/ }));
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(1));
    const asked = seen.filter((s) => s.url.pathname.endsWith("/notes") && !s.url.searchParams.has("limit")).at(-1)
      ?.url.searchParams;
    expect([asked?.get("status"), asked?.get("state")]).toEqual(["open", "needs_review"]);
    await user.click(screen.getByRole("radio", { name: /Open/ }));
    // One search over text, tags, author, symbol and file.
    const search = screen.getByRole("searchbox", { name: "Search notes" });
    await user.type(search, "TODO");
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(1));
    expect(within(list).getByRole("button", { name: /Note n1/ })).toBeTruthy();
    await user.clear(search);
    await user.type(search, "nowhere");
    expect(await screen.findByText("No note here holds “nowhere”.")).toBeTruthy();
    await user.clear(search);
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(2));
    await user.click(within(list).getByRole("button", { name: /Note n1/ }));
    expect(history.location.search).toContain("note=n1");
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const card = await within(inspector).findByRole("article", { name: "Note by Ann" });
    // The body is Markdown: its line break is kept as one.
    const body = card.querySelector(".cx-note-body p");
    expect(body?.innerHTML).toBe("Note n1<br>more lines");
    expect(card.textContent).toContain("On Shape.area");
    await user.click(within(card).getByRole("button", { name: "Resolve" }));
    await waitFor(() => expect(seen.find((x) => x.method === "PATCH")?.body).toEqual({ status: "resolved" }));
    // A resolved note leaves the Open list but stays in the inspector.
    expect(await within(inspector).findByRole("button", { name: "Reopen" })).toBeTruthy();
    expect(aloud()).toBe("Note changed");
    await user.click(within(inspector).getByRole("button", { name: "Delete" }));
    await user.click(within(inspector).getByRole("button", { name: "Keep it" }));
    expect(seen.some((s) => s.method === "DELETE")).toBe(false);
    await user.click(within(inspector).getByRole("button", { name: "Delete" }));
    await user.click(within(inspector).getByRole("button", { name: "Delete this note for good" }));
    await waitFor(() => expect(seen.some((s) => s.method === "DELETE" && s.url.pathname.endsWith("/n1"))).toBe(true));
    // The deleted note leaves the inspector and the address.
    await waitFor(() => expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull());
    expect(aloud()).toBe("Note deleted");
    expect(history.location.search).not.toContain("note=");
    await user.click(screen.getByRole("radio", { name: /^All/ }));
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
    await waitFor(() => expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull());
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
    expect(history.location.search).toContain("view=graph"); // the Explorer opens on the code otherwise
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
    ).toEqual(["method Shape.perimeter app/a.py"]);
    await user.click(within(choices).getByRole("button"));
    await waitFor(() =>
      expect(seen.find((x) => x.method === "PATCH")?.body).toEqual({ symbol_id: "py:app/a.py:Shape.perimeter" }),
    );
    // Back on the note, now on its new symbol.
    expect(await within(inspector).findByText("Shape.perimeter")).toBeTruthy();
  });

  it("opens Move without the error of an earlier failed write", async () => {
    const user = userEvent.setup();
    const { failWrite } = app([note("n1")], "/notes?note=n1");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const card = await within(inspector).findByRole("article");
    failWrite.add("n1");
    await user.click(within(card).getByRole("button", { name: "Resolve" }));
    expect(await within(card).findByRole("alert")).toBeTruthy();
    await user.click(within(card).getByRole("button", { name: "Move" }));
    within(inspector).getByRole("region", { name: "Move this note" });
    expect(within(inspector).queryByText(/Could not move/)).toBeNull();
  });

  it("holds Move while a write is under way, so its result is not dropped", async () => {
    const user = userEvent.setup();
    const { hold } = app([note("n1")], "/notes?note=n1");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const card = await within(inspector).findByRole("article");
    let open = () => {};
    hold.gate = new Promise<void>((r) => {
      open = r;
    });
    await user.click(within(card).getByRole("button", { name: "Resolve" }));
    const move = within(card).getByRole("button", { name: "Move" });
    await waitFor(() => expect(move.hasAttribute("disabled")).toBe(true));
    open();
    await waitFor(() =>
      expect(within(inspector).getByRole("button", { name: "Move" }).hasAttribute("disabled")).toBe(false),
    );
    expect(within(inspector).getByRole("button", { name: "Reopen" })).toBeTruthy();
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

  it("says that git ignores the notes folder once sharing is on", async () => {
    const user = userEvent.setup();
    gitIgnores = true;
    app([]);
    const box = await screen.findByRole("checkbox", { name: /Share notes through git/ });
    await waitFor(() => expect((box as HTMLInputElement).disabled).toBe(false));
    expect(screen.queryByText(/Git ignores/)).toBeNull();
    await user.click(box);
    expect(await screen.findByText(/Git ignores \.codeithax\/notes, so nobody else gets these notes/)).toBeTruthy();
  });

  it("adds, edits and lists a symbol's notes from its Notes tab, signed with a remembered name", async () => {
    const user = userEvent.setup();
    const s = server([note("n1", { anchor_symbol: "py:app/b.py:other" })]);
    const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch: s.fetch });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ApiContext.Provider value={api}>
          <Announcer />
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
    expect(aloud()).toBe("Note added");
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

  it("adds a note on an inner block of the symbol from its Notes tab (ADR-49)", async () => {
    const user = userEvent.setup();
    const s = server([]);
    const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch: s.fetch });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ApiContext.Provider value={api}>
          <SymbolNotes ws="w1" id="py:app/a.py:Shape.area" />
        </ApiContext.Provider>
      </QueryClientProvider>,
    );
    const form = await screen.findByRole("form", { name: "Add note" });
    const on = (await within(form).findByRole("combobox", { name: "On" })) as HTMLSelectElement;
    expect(Array.from(on.options).map((o) => o.textContent)).toEqual([
      "The whole symbol",
      "for[1], lines 4 to 6",
      "for[1]/if[1], line 5",
    ]);
    await user.selectOptions(on, "for[1]/if[1]");
    await user.type(within(form).getByRole("textbox", { name: "Note (Markdown)" }), "Off by one?");
    await user.click(within(form).getByRole("button", { name: "Add note" }));
    await waitFor(() =>
      expect((s.seen.find((x) => x.method === "POST")?.body as { symbol_id?: string } | undefined)?.symbol_id).toBe(
        "py:app/a.py:Shape.area/for[1]/if[1]",
      ),
    );
    const card = await screen.findByRole("article");
    expect(card.textContent).toContain("On the block for[1]/if[1], lines 4 to 6");
    // A fresh form puts the next note on the whole symbol again.
    const again = screen.getByRole("form", { name: "Add note" });
    expect((within(again).getByRole("combobox", { name: "On" }) as HTMLSelectElement).value).toBe("");
  });

  it("puts the note on the whole symbol when the chosen block is gone after the blocks are read again", async () => {
    const user = userEvent.setup();
    const s = server([]);
    const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch: s.fetch });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ApiContext.Provider value={api}>
          <SymbolNotes ws="w1" id="py:app/a.py:Shape.area" />
        </ApiContext.Provider>
      </QueryClientProvider>,
    );
    const form = await screen.findByRole("form", { name: "Add note" });
    const on = (await within(form).findByRole("combobox", { name: "On" })) as HTMLSelectElement;
    await user.selectOptions(on, "for[1]/if[1]");
    // An edit removes the if; an index pass reads the blocks again.
    s.blocks.pop();
    await client.invalidateQueries({ queryKey: ["symbol-blocks"] });
    await waitFor(() => expect(on.options.length).toBe(2));
    expect(on.value).toBe("");
    // Listed again later (an undo), it stays dropped: the user did not choose it again.
    s.blocks.push({ path: "for[1]/if[1]", kind: "if", start_line: 5, end_line: 5 });
    await client.invalidateQueries({ queryKey: ["symbol-blocks"] });
    await waitFor(() => expect(on.options.length).toBe(3));
    expect(on.value).toBe("");
    await user.type(within(form).getByRole("textbox", { name: "Note (Markdown)" }), "Still here?");
    await user.click(within(form).getByRole("button", { name: "Add note" }));
    await waitFor(() =>
      expect((s.seen.find((x) => x.method === "POST")?.body as { symbol_id?: string } | undefined)?.symbol_id).toBe(
        "py:app/a.py:Shape.area",
      ),
    );
  });

  it("offers no block choice when the symbol's blocks cannot be read", async () => {
    const s = server([]);
    const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch: s.fetch });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ApiContext.Provider value={api}>
          <SymbolNotes ws="w1" id="py:app/a.py:Shape.perimeter" />
        </ApiContext.Provider>
      </QueryClientProvider>,
    );
    const form = await screen.findByRole("form", { name: "Add note" });
    await waitFor(() => expect(s.seen.some((x) => x.url.pathname.endsWith("/symbol/blocks"))).toBe(true));
    expect(within(form).queryByRole("combobox", { name: "On" })).toBeNull();
  });

  it("searches a note's text, tags, author, symbol and file, every word, any case (NOTE-06)", () => {
    const n = note("n9", {
      body: "Check the rounding",
      tags: ["units"],
      author: "Bo",
      anchor_symbol: "py:lib/geo.py:Circle.area",
    });
    for (const hit of ["rounding", "UNITS", "bo", "Circle.area", "lib/geo.py", "geo rounding", ""]) {
      expect([hit, noteMatches(n, hit)]).toEqual([hit, true]);
    }
    for (const miss of ["Ann", "app/a.py", "todo", "rounding todo"]) {
      expect([miss, noteMatches(n, miss)]).toEqual([miss, false]);
    }
    expect(noteMatches(note("n8", { author: null, anchor_symbol: null }), "Ann")).toBe(false);
  });

  it("splits tags on commas and drops empty ones and repeats", () => {
    expect(parseTags(" a, b,,a ,  ")).toEqual(["a", "b"]);
    expect(parseTags("")).toEqual([]);
  });
});
