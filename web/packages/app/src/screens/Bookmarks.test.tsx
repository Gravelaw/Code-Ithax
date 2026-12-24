import { createApiClient } from "@codeithax/api-client";
import type { Bookmark } from "@codeithax/ui-core/views/bookmarks/BookmarkParts.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App.tsx";
import { aloud } from "../aloud.ts";
import { inFolder } from "./inFolder.ts";

const mark = (id: string, over: Partial<Bookmark> = {}): Bookmark => ({
  id,
  category: null,
  comment: null,
  created_at: "2026-12-11T09:00:00+00:00",
  updated_at: "2026-12-11T09:00:00+00:00",
  anchor_symbol: "py:app/a.py:Shape.area",
  anchor_state: "attached",
  ...over,
});

type Seen = { method: string; url: URL; body: unknown };

/** A server holding bookmarks in memory, so writes show up in the next read. */
function app(start: Bookmark[], path = "/bookmarks") {
  const marks = [...start];
  // `fail` makes the next PATCH fail; `gate`, when set, holds PATCHes until it settles.
  const writes: { fail: boolean; gate?: Promise<void> } = { fail: false };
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
    if (p === "/api/v1/ws/w1/bookmarks") {
      const q = url.searchParams;
      const items = marks.filter(
        (b) =>
          (!q.get("category") || b.category === q.get("category")) &&
          (!q.get("state") || b.anchor_state === q.get("state")) &&
          (!q.get("prefix") || b.anchor_symbol.split(":")[1]?.startsWith(q.get("prefix") ?? "")),
      );
      const categories = [...new Set(marks.map((b) => b.category).filter((c): c is string => Boolean(c)))].sort();
      return json(200, { items, total: items.length, categories });
    }
    if (p === "/api/v1/ws/w1/symbols") {
      const items = [
        { id: "py:app/a.py:Shape.area", qualname: "Shape.area" },
        { id: "py:app/a.py:Shape.size", qualname: "Shape.size" },
      ].map((x) => ({
        ...x,
        kind: "method",
        name: x.qualname.split(".").pop(),
        path: "app/a.py",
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
    const id = p.split("/").at(-1) ?? "";
    const i = marks.findIndex((b) => b.id === id);
    if (!p.startsWith("/api/v1/ws/w1/bookmarks/")) return json(404, { status: 404 });
    if (i < 0) return json(404, { status: 404, detail: `no bookmark ${id}` });
    if (req.method === "DELETE") {
      marks.splice(i, 1);
      return json(204, null);
    }
    if (req.method === "PATCH") {
      await writes.gate;
      if (writes.fail) {
        writes.fail = false;
        return json(500, { status: 500, detail: "disk full" });
      }
    }
    const was = marks[i] as Bookmark;
    marks[i] = {
      ...was,
      ...(body.category !== undefined ? { category: body.category || null } : {}),
      ...(body.comment !== undefined ? { comment: body.comment || null } : {}),
      ...(body.symbol_id ? { anchor_symbol: body.symbol_id, anchor_state: "attached" } : {}),
    };
    return json(200, marks[i]);
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { seen, marks, history, client, writes };
}

afterEach(cleanup);

describe("bookmarks", () => {
  it("lists what the address says (NAV-04)", async () => {
    const { seen } = app([mark("b1", { category: "Docs" })], "/bookmarks?category=Docs&review=true&in=lib");
    expect(await screen.findByText(/^No bookmarks match/)).toBeTruthy();
    expect((screen.getByRole("combobox", { name: "Folder" }) as HTMLSelectElement).value).toBe("lib");
    expect(screen.getByRole("button", { name: "Needs review only" }).getAttribute("aria-pressed")).toBe("true");
    const asked = seen.filter((s) => s.url.pathname.endsWith("/bookmarks")).map((s) => s.url.search);
    expect(asked).toContain("?category=Docs&state=needs_review&prefix=lib");
  });

  it("lists bookmarks, filters them by category, needs review and folder, and edits and deletes one (ADPT-08)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app([
      mark("b1", { category: "Refactor", comment: "Split this\nlater" }),
      mark("b2", { anchor_symbol: "py:lib/b.py:load", anchor_state: "needs_review" }),
      mark("b3", { anchor_symbol: "py:lib/c.py:save", category: "Docs" }),
    ]);
    const list = await screen.findByRole("list", { name: "Bookmarks" });
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(3));
    // A row: symbol, category or "no category", first line of the comment, and needs review.
    expect(within(list).getByRole("button", { name: /Shape\.area\s*Refactor · Split this$/ })).toBeTruthy();
    expect(within(list).getByRole("button", { name: /load\s*no category\s*Needs review/ })).toBeTruthy();
    const category = screen.getByRole("combobox", { name: "Category" });
    expect(
      within(category)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Any category", "Docs", "Refactor"]);
    await user.selectOptions(category, "Docs");
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(1));
    expect(seen.at(-1)?.url.searchParams.get("category")).toBe("Docs");
    await user.selectOptions(category, "");
    await user.click(screen.getByRole("button", { name: "Needs review only" }));
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(1));
    expect(seen.at(-1)?.url.searchParams.get("state")).toBe("needs_review");
    await user.click(screen.getByRole("button", { name: "Needs review only" }));
    inFolder(history, "lib");
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(2));
    expect(
      seen
        .filter((s) => s.url.pathname.endsWith("/bookmarks"))
        .at(-1)
        ?.url.searchParams.get("prefix"),
    ).toBe("lib");
    await user.selectOptions(screen.getByRole("combobox", { name: "Folder" }), "All folders");
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(3));
    // Select one: the inspector edits its category and comment.
    await user.click(within(list).getByRole("button", { name: /Shape\.area/ }));
    expect(history.location.search).toContain("mark=b1");
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const card = await within(inspector).findByRole("article", { name: "Bookmark on Shape.area" });
    const cat = within(card).getByRole("combobox", { name: "Category" });
    expect((cat as HTMLInputElement).value).toBe("Refactor");
    await user.clear(cat);
    await user.type(cat, " Docs ");
    await user.clear(within(card).getByRole("textbox", { name: "Comment" }));
    await user.type(within(card).getByRole("textbox", { name: "Comment" }), "Explain it");
    await user.click(within(card).getByRole("button", { name: "Save" }));
    expect(await within(card).findByText("Saved.")).toBeTruthy();
    expect(aloud()).toBe("Bookmark changed");
    expect(within(card).queryByRole("status")).toBeNull(); // said once
    expect(seen.find((s) => s.method === "PATCH")?.body).toEqual({ category: "Docs", comment: "Explain it" });
    await waitFor(() =>
      expect(within(list).getByRole("button", { name: /Shape\.area\s*Docs · Explain it/ })).toBeTruthy(),
    );
    // Delete asks once more.
    await user.click(within(card).getByRole("button", { name: "Delete" }));
    await user.click(within(card).getByRole("button", { name: "Keep it" }));
    expect(seen.some((s) => s.method === "DELETE")).toBe(false);
    await user.click(within(card).getByRole("button", { name: "Delete" }));
    await user.click(within(card).getByRole("button", { name: "Delete this bookmark" }));
    await waitFor(() => expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull());
    expect(aloud()).toBe("Bookmark removed");
    expect(history.location.search).not.toContain("mark=");
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(2));
  });

  it("moves a bookmark, keeps the form in step with the stored bookmark until edited, and drops a category gone", async () => {
    const user = userEvent.setup();
    const { seen, marks, client } = app([mark("b1", { category: "Docs", anchor_state: "needs_review" })]);
    const list = await screen.findByRole("list", { name: "Bookmarks" });
    await screen.findByRole("option", { name: "Docs" });
    await user.selectOptions(screen.getByRole("combobox", { name: "Category" }), "Docs");
    await waitFor(() => expect(seen.at(-1)?.url.searchParams.get("category")).toBe("Docs"));
    await user.click(within(list).getByRole("button", { name: /Shape\.area/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const card = await within(inspector).findByRole("article");
    const comment = within(card).getByRole("textbox", { name: "Comment" }) as HTMLTextAreaElement;
    // A change from elsewhere reaches the untouched form.
    (marks[0] as Bookmark).comment = "From another tab";
    await client.invalidateQueries({ queryKey: ["bookmarks"] });
    await waitFor(() => expect(comment.value).toBe("From another tab"));
    // The saved category shows as the server kept it, trimmed.
    const cat = within(card).getByRole("combobox", { name: "Category" }) as HTMLInputElement;
    await user.clear(cat);
    await user.type(cat, "  Later  ");
    await user.click(within(card).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(cat.value).toBe("Later"));
    // Docs is no longer in use, so the Category filter lets go of it.
    await waitFor(() =>
      expect(
        seen
          .filter((x) => x.url.pathname.endsWith("/bookmarks"))
          .at(-1)
          ?.url.searchParams.has("category"),
      ).toBe(false),
    );
    expect((screen.getAllByRole("combobox", { name: "Category" })[0] as HTMLSelectElement).value).toBe("");
    // Move it to another symbol.
    await user.click(within(card).getByRole("button", { name: "Move" }));
    const move = within(inspector).getByRole("region", { name: "Move this bookmark" });
    await user.type(within(move).getByRole("textbox", { name: "Move to the symbol named" }), "Shape{Enter}");
    const choices = await within(move).findByRole("list", { name: "Symbols to move to" });
    await user.click(within(choices).getByRole("button", { name: /Shape\.size/ }));
    await waitFor(() =>
      expect(seen.filter((x) => x.method === "PATCH").at(-1)?.body).toEqual({ symbol_id: "py:app/a.py:Shape.size" }),
    );
    expect(await within(inspector).findByRole("article", { name: "Bookmark on Shape.size" })).toBeTruthy();
    expect(within(inspector).queryByText(/Needs review/)).toBeNull();
  });

  it("holds the fields while a save is under way, and opens Move without an earlier failed save's error", async () => {
    const user = userEvent.setup();
    const { writes } = app([mark("b1", { comment: "Old" })], "/bookmarks?mark=b1");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const card = await within(inspector).findByRole("article");
    // A save that fails, then Move: the move panel shows no error until a move fails.
    writes.fail = true;
    await user.click(within(card).getByRole("button", { name: "Save" }));
    expect(await within(card).findByRole("alert")).toBeTruthy();
    await user.click(within(card).getByRole("button", { name: "Move" }));
    within(inspector).getByRole("region", { name: "Move this bookmark" });
    expect(within(inspector).queryByText(/Could not move/)).toBeNull();
    await user.click(within(inspector).getByRole("button", { name: "Cancel" }));
    // A held save keeps the fields closed, so nothing typed then is lost.
    let open = () => {};
    writes.gate = new Promise<void>((r) => {
      open = r;
    });
    const card2 = await within(inspector).findByRole("article");
    const comment2 = within(card2).getByRole("textbox", { name: "Comment" }) as HTMLTextAreaElement;
    await user.clear(comment2);
    await user.type(comment2, "New");
    await user.click(within(card2).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(comment2.matches(":disabled")).toBe(true));
    expect((within(card2).getByRole("combobox", { name: "Category" }) as HTMLInputElement).matches(":disabled")).toBe(
      true,
    );
    // Move waits for the save too, so the save's result is not dropped.
    expect(within(card2).getByRole("button", { name: "Move" }).hasAttribute("disabled")).toBe(true);
    open();
    await waitFor(() => expect(comment2.matches(":disabled")).toBe(false));
    expect(comment2.value).toBe("New");
  });

  it("keeps a save's own answer in the fields while the shown bookmark is still the old one", async () => {
    const user = userEvent.setup();
    const { client } = app([mark("b1", { comment: "Old" })], "/bookmarks?mark=b1");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const card = await within(inspector).findByRole("article");
    // The lists are neither updated in place nor read again until the end, so the view keeps the old
    // bookmark after the save.
    const spies = [
      vi.spyOn(client, "setQueriesData").mockImplementation(() => []),
      vi.spyOn(client, "invalidateQueries").mockImplementation(async () => {}),
    ];
    const comment = within(card).getByRole("textbox", { name: "Comment" }) as HTMLTextAreaElement;
    await user.clear(comment);
    await user.type(comment, "New");
    await user.click(within(card).getByRole("button", { name: "Save" }));
    expect(await within(card).findByText(/Saved/)).toBeTruthy();
    expect(comment.value).toBe("New");
    for (const s of spies) s.mockRestore();
    // Once the lists are read again the stored bookmark says the same.
    await client.invalidateQueries();
    await waitFor(() => expect(comment.value).toBe("New"));
  });

  it("shows a bookmark that needs review with its banner, opens its symbol on the graph, and says when none match", async () => {
    const user = userEvent.setup();
    const { history } = app([mark("b2", { anchor_state: "needs_review" })], "/bookmarks?mark=b2");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect((await within(inspector).findByRole("status")).textContent).toContain("Needs review");
    await user.click(within(inspector).getByRole("button", { name: "Show on graph" }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(history.location.search).toContain("symbol=");
    expect(history.location.search).toContain("view=graph"); // the Explorer opens on the code otherwise
    cleanup();
    app([]);
    expect(await screen.findByText(/No bookmarks match\. Bookmark a symbol from its inspector/)).toBeTruthy();
  });
});
