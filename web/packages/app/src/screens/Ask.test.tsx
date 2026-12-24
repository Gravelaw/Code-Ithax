import { createApiClient } from "@codeithax/api-client";
import { asksWhereItStarts } from "@codeithax/ui-core/views/Ask.tsx";
import { wordsOf } from "@codeithax/ui-core/views/ask/ConceptPanel.tsx";
import { bestStep, linesThatAnswer } from "@codeithax/ui-core/views/ask/ReadingPath.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { aloud } from "../aloud.ts";

const step = (n: number, name: string, more: object = {}) => ({
  step: n,
  id: `py:shop.py:${name}`,
  name,
  qualname: name,
  kind: "function",
  path: "shop.py",
  lang: "py",
  start_line: n * 10,
  end_line: n * 10 + 2,
  signature: `def ${name}()`,
  doc: `Does ${name}.`,
  matched: [],
  via: null,
  known: false,
  stale: false,
  detail: "line",
  code: null,
  inside: null,
  cut: null,
  ...more,
});
const ANSWER = {
  question: "how is a parcel sent",
  words: ["parcel", "sent"],
  concepts: [{ term: "parcel", meaning: "What we ship." }],
  missing: ["zebra"],
  budget: 2000,
  tokens: 900,
  steps: [
    step(1, "post"),
    step(2, "send_parcel", { matched: ["parcel"], detail: "excerpt", code: "21:   book()", end_line: 120 }),
    step(3, "Label", { kind: "class" }),
  ],
  links: [
    { src: "py:shop.py:post", dst: "py:shop.py:send_parcel", kind: "calls", confidence: "medium" },
    { src: "py:shop.py:send_parcel", dst: "py:shop.py:Label", kind: "inherits", confidence: "medium" },
    { src: "py:shop.py:send_parcel", dst: "py:shop.py:gone", kind: "calls", confidence: "low" },
    { src: "py:shop.py:Label", dst: "py:shop.py:post", kind: "passes", confidence: "high" },
  ],
  more: [{ id: "py:shop.py:weigh", name: "weigh", kind: "function", path: "shop.py" }],
  text: "",
};
type Word = { term: string; status: string; meaning: string; aliases: string[] };
const word = (w: Partial<Word>) => ({
  term: "parcel",
  status: "draft",
  meaning: "A box.",
  drafted_meaning: "A box.",
  aliases: [],
  home: { id: "py:shop.py:Parcel", name: "Parcel", kind: "class", path: "shop.py" },
  symbols: 5,
  files: 2,
  ...w,
});

function setup(path: string, answer: object = ANSWER, open = true) {
  const words = new Map([
    ["parcel", word({})],
    ["turtle", word({ term: "turtle", status: "hidden", meaning: "", home: null } as Partial<Word>)],
  ]);
  const asked: string[] = [];
  const paths: string[] = [];
  const sent: [string, string, unknown][] = [];
  const server = { broken: false };
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    paths.push(url.pathname);
    const term = url.searchParams.get("term") ?? "";
    let status = 200;
    let body: unknown = { items: [], total: 0 };
    if (url.pathname.endsWith("/ws"))
      body = open ? [{ id: "w1", name: "demo", root: "/p/demo", langs: ["py"], trusted: false }] : [];
    else if (url.pathname.endsWith("/explore")) {
      asked.push(url.searchParams.get("q") ?? "");
      body = answer;
    } else if (url.pathname.endsWith("/source")) {
      const start = Number(url.searchParams.get("start"));
      const end = Number(url.searchParams.get("end"));
      const lines = Array.from({ length: end - start + 1 }, (_, i) => `line_${start + i}`);
      body = { path: "shop.py", start_line: start, lines, stale: false };
    } else if (url.pathname.endsWith("/concepts")) {
      const hidden = url.searchParams.get("status") === "hidden";
      const items = [...words.values()].filter((w) => (w.status === "hidden") === hidden);
      body = { items, counts: { approved: 0, hidden: 1, draft: 1 } };
    } else if (url.pathname.endsWith("/concept")) {
      if (req.method !== "GET") sent.push([req.method, term, req.method === "PUT" ? await req.json() : null]);
      if (req.method === "DELETE") {
        words.set(term, word({ term }));
        return new Response(null, { status: 204 });
      }
      if (req.method === "PUT") words.set(term, word({ term, ...(sent.at(-1)?.[2] as Partial<Word>) }));
      const w = words.get(term) ?? [...words.values()].find((x) => x.aliases.some((a) => term === `${a}s`));
      if (server.broken) {
        status = 500;
        body = { status: 500, detail: "it broke" };
      } else if (w)
        body = {
          ...w,
          key: w.term.replace(/s$/, ""),
          in_code: w.term !== "shipment",
          code: [{ id: "py:shop.py:Parcel", name: "Parcel", kind: "class", path: "shop.py", doc: "A box." }],
          related: [{ term: "carrier", uses: 2, used_by: 0 }],
        };
      else {
        status = 404;
        body = { status: 404, detail: `no concept ${term}` };
      }
    }
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:9", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { user: userEvent.setup(), asked, sent, history, paths, words, client, server };
}

describe("Find code", () => {
  afterEach(cleanup);

  it("lists the code to read, in order, and promises no written answer", async () => {
    const { user, asked, history } = setup("/ask");
    expect(await screen.findByRole("heading", { level: 1, name: "Find code" })).toBeTruthy();
    expect(screen.getByText(/It does not write an explanation\./)).toBeTruthy();
    await user.type(screen.getByLabelText("What are you looking for?"), "how is a parcel sent");
    await user.click(screen.getByRole("button", { name: "Find code" }));
    const path = await screen.findByRole("list", { name: "Reading order" });
    expect(asked).toEqual(["how is a parcel sent"]);
    expect(history.location.search).toContain("q=how");
    expect(
      screen.getByText(/3 places to read, callers before what they call\. Not found in the code: zebra\./),
    ).toBeTruthy();
    expect(screen.getByText(/What we ship\./)).toBeTruthy();
    // The step that says most of the question's words is open; its line that answers is marked.
    const heads = within(path).getAllByRole("button", { expanded: false });
    expect(heads.map((h) => h.id)).toEqual(["cx-ask-step-1", "cx-ask-step-3"]);
    expect((await within(path).findByText("line_21")).closest("mark")).toBeTruthy();
    expect(within(path).getByText("line_20").closest("mark")).toBeNull();
    const code = within(path).getByRole("figure", { name: "Code of send_parcel" });
    expect(code.querySelector("pre")?.tabIndex).toBe(0); // the arrow keys scroll it
    // A screen reader is told what was found, not the code.
    expect(screen.getByText(/3 places to read/).closest("[role=status]")).toBeTruthy();
    expect(path.closest("[role=status], [aria-live]")).toBeNull();
    // Long code is cut, and the rest is one press away.
    expect(within(path).queryByText("line_120")).toBeNull();
    await user.click(within(path).getByRole("button", { name: "Show all 101 lines" }));
    expect(await within(path).findByText("line_120")).toBeTruthy();
    // How it joins the others leads there.
    expect(within(path).getByText("Builds on")).toBeTruthy();
    expect(within(path).getByText("Hands on").parentElement?.textContent).toBe("Hands on1 post");
    await user.click(within(path).getByRole("button", { name: "3 Label" }));
    expect(document.activeElement?.id).toBe("cx-ask-step-3");
    expect(document.activeElement?.getAttribute("aria-expanded")).toBe("true");
    expect(
      within(screen.getByRole("list", { name: "Also matches" })).getByRole("link", { name: "weigh" }),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Clear" }));
    expect(await screen.findByRole("list", { name: "Words" })).toBeTruthy();
  });

  it("suggests the project's words to look for, and shows names in backticks as code", async () => {
    const { user, asked } = setup("/ask", { ...ANSWER, steps: [step(1, "post", { doc: "Sends a `Parcel`." })] });
    await user.click(await screen.findByRole("button", { name: "Code about parcel" }));
    await waitFor(() => expect(asked).toEqual(["parcel"]));
    expect((await screen.findByText("Parcel", { selector: ".cx-ask-doc code" })).parentElement?.textContent).toBe(
      "Sends a Parcel.",
    );
  });

  it("finds the code to read about a word from its panel", async () => {
    const { user, asked } = setup("/ask?word=parcel");
    await user.click(await screen.findByRole("button", { name: "Find the code to read about it" }));
    await waitFor(() => expect(asked).toEqual(["parcel"]));
  });

  it("says when nothing matches, and leads a search for the start to Flows", async () => {
    setup("/ask?q=where does it start", { ...ANSWER, steps: [], links: [], more: [], concepts: [] });
    expect(await screen.findByText(/Nothing in the code matches these words/)).toBeTruthy();
    const main = screen.getByRole("main");
    expect(within(main).getByRole("link", { name: "Flows" }).getAttribute("href")).toBe("/flows");
  });

  it("approves a word with other words for it, hides it and takes it back", async () => {
    const { user, sent } = setup("/ask");
    await user.click(await screen.findByRole("button", { name: /^parcel/ }));
    const panel = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(panel).findByText(/Draft · from/)).toBeTruthy();
    expect(within(panel).getByText("uses it 2×")).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Edit" }));
    await user.clear(within(panel).getByLabelText("Meaning"));
    await user.type(within(panel).getByLabelText("Meaning"), "What we ship.");
    await user.type(within(panel).getByLabelText("Other words for it"), "shipment, , box ");
    await user.click(within(panel).getByRole("button", { name: "Approve" }));
    expect(await within(panel).findByText("Also called shipment, box.")).toBeTruthy();
    expect(aloud()).toBe("Word saved");
    expect(sent.at(-1)).toEqual([
      "PUT",
      "parcel",
      { status: "approved", meaning: "What we ship.", aliases: ["shipment", "box"] },
    ]);
    await user.click(within(panel).getByRole("button", { name: "Hide" }));
    expect(await within(panel).findByText(/Hidden · from/)).toBeTruthy();
    expect(sent.at(-1)?.[2]).toEqual({ status: "hidden", meaning: "What we ship.", aliases: ["shipment", "box"] });
    await user.click(within(panel).getByRole("button", { name: "Back to the draft" }));
    expect(await within(panel).findByText(/Draft · from/)).toBeTruthy();
    expect(sent.at(-1)?.[0]).toBe("DELETE");
  });

  it("says at once that a word could not be saved (NFR-11)", async () => {
    const { user, server } = setup("/ask?word=parcel");
    const panel = await screen.findByRole("complementary", { name: "Inspector" });
    const approve = await within(panel).findByRole("button", { name: "Approve" });
    server.broken = true;
    await user.click(approve);
    expect((await within(panel).findByRole("alert")).textContent).toBe("Could not save. it broke");
  });

  it("decides on the word it shows when it was opened by another word for it, and closes the form", async () => {
    const { user, sent } = setup("/ask?word=parcel");
    const panel = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(panel).findByRole("button", { name: "Edit" }));
    await user.type(within(panel).getByLabelText("Other words for it"), "shipment");
    await user.click(within(panel).getByRole("button", { name: "Approve" }));
    await within(panel).findByText("Also called shipment.");
    await user.type(await screen.findByLabelText("Find a word"), "shipments");
    await user.click(await screen.findByRole("button", { name: "Add “shipments”" }));
    expect(await within(panel).findByRole("heading", { name: "parcel" })).toBeTruthy();
    // Saved with nothing changed: the form closes all the same.
    await user.click(await within(panel).findByRole("button", { name: "Edit" }));
    await user.click(within(panel).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(within(panel).queryByLabelText("Meaning")).toBeNull());
    await user.click(within(panel).getByRole("button", { name: "Back to the draft" }));
    await waitFor(() =>
      expect(sent.map(([how, term]) => `${how} ${term}`)).toEqual(["PUT parcel", "PUT parcel", "DELETE parcel"]),
    );
  });

  it("keeps what is being typed when the code is indexed again, but not for another word", async () => {
    const { user, words, client, sent, server } = setup("/ask?word=parcel");
    const panel = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(panel).findByRole("button", { name: "Edit" }));
    await user.type(within(panel).getByLabelText("Meaning"), " Always one.");
    words.set("parcel", word({ meaning: "A crate." }));
    await client.invalidateQueries({ queryKey: ["concept"] });
    await within(panel).findByText("A crate."); // read anew
    expect((within(panel).getByLabelText("Meaning") as HTMLTextAreaElement).value).toBe("A box. Always one.");
    await user.click(within(panel).getByRole("button", { name: "Approve" }));
    expect(await within(panel).findByText("A box. Always one.", { selector: "p" })).toBeTruthy();
    await waitFor(() => expect(within(panel).queryByLabelText("Meaning")).toBeNull());
    expect(sent.at(-1)?.[2]).toEqual({ status: "approved", meaning: "A box. Always one.", aliases: [] });
    // The code writes the word another way now: it is the same word.
    await user.click(within(panel).getByRole("button", { name: "Edit" }));
    await user.type(within(panel).getByLabelText("Meaning"), " Kept.");
    words.set("parcel", word({ term: "parcels", meaning: "A box." }));
    await client.invalidateQueries({ queryKey: ["concept"] });
    await within(panel).findByRole("heading", { name: "parcels" });
    expect((within(panel).getByLabelText("Meaning") as HTMLTextAreaElement).value).toBe("A box. Always one. Kept.");
    // It could not be read anew: the word stays, and what is typed.
    server.broken = true;
    await client.invalidateQueries({ queryKey: ["concept"] });
    await within(panel).findByText(/Could not load this word\. it broke/);
    expect((within(panel).getByLabelText("Meaning") as HTMLTextAreaElement).value).toBe("A box. Always one. Kept.");
    server.broken = false;
    // The word turns out to be another one's: what was typed for it is not that one's meaning.
    words.set("parcel", word({ term: "crate", status: "approved", meaning: "A wooden box." }));
    await client.invalidateQueries({ queryKey: ["concept"] });
    await within(panel).findByRole("heading", { name: "crate" });
    expect(within(panel).queryByLabelText("Meaning")).toBeNull();
  });

  it("asks for no word without a project, and has no inspector until one is picked", async () => {
    const { paths } = setup("/ask?word=parcel", ANSWER, false);
    await screen.findByLabelText("What are you looking for?");
    await waitFor(() => expect(paths.some((p) => p.endsWith("/ws"))).toBe(true));
    await new Promise((r) => setTimeout(r, 50)); // time for a request that should not be made
    expect(paths.filter((p) => p.endsWith("/concept"))).toEqual([]);
    cleanup();
    setup("/ask");
    await screen.findByRole("list", { name: /words/i });
    expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull();
  });

  it("says that a word the code does not have is deleted, also when its other word is in the code", async () => {
    const { words } = setup("/ask?word=shipment");
    words.set("shipment", word({ term: "shipment", status: "approved", aliases: ["parcel"] }));
    const panel = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(panel).findByRole("button", { name: "Delete" })).toBeTruthy();
    expect(within(panel).queryByRole("button", { name: "Back to the draft" })).toBeNull();
  });

  it("adds a word the code does not have, and shows the hidden ones", async () => {
    const { user, sent } = setup("/ask");
    await user.type(await screen.findByLabelText("Find a word"), "Parcel");
    await screen.findByRole("button", { name: /^parcel/ });
    expect(screen.queryByRole("button", { name: /^Add/ })).toBeNull(); // it is there already
    await user.clear(screen.getByLabelText("Find a word"));
    await user.type(screen.getByLabelText("Find a word"), "CI/CD");
    await user.click(await screen.findByRole("button", { name: "Add “CI/CD”" }));
    const panel = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(panel).findByText(/not one of the project's words yet/)).toBeTruthy();
    const add = within(panel).getByRole("button", { name: "Add word" });
    expect((add as HTMLButtonElement).disabled).toBe(true);
    await user.type(within(panel).getByLabelText("Meaning"), "How we release.");
    await user.click(add);
    await waitFor(() =>
      expect(sent).toEqual([["PUT", "CI/CD", { status: "approved", meaning: "How we release.", aliases: [] }]]),
    );
    await user.clear(screen.getByLabelText("Find a word"));
    await user.click(screen.getByRole("button", { name: "Show 1 hidden" }));
    expect(await screen.findByRole("button", { name: /^turtle/ })).toBeTruthy();
  });

  it("is offered by the palette and the symbol search for more than one word", async () => {
    const { user, asked, history } = setup("/explorer");
    await user.type(await screen.findByLabelText("Find a function or class"), "send a parcel");
    const link = await screen.findByRole("link", { name: "Find code about “send a parcel”" });
    expect(link.getAttribute("href")).toContain("/ask?q=send");
    await user.keyboard("{Control>}k{/Control}");
    const field = await screen.findByRole("searchbox", { name: "Go to a function, class, file or command" });
    await user.type(field, "parcel");
    expect(screen.queryByRole("menuitem", { name: /^Find code about/ })).toBeNull();
    await user.type(field, " sent");
    await user.click(await screen.findByRole("menuitem", { name: "Find code about “parcel sent”" }));
    await waitFor(() => expect(asked).toEqual(["parcel sent"]));
    expect(history.location.pathname).toBe("/ask");
  });

  it("reads excerpts, picks the step to open and knows a search for the start", () => {
    expect([...linesThatAnswer({ detail: "excerpt", code: "3: a\n17:   b: 4" })]).toEqual([3, 17]);
    expect(linesThatAnswer({ detail: "whole", code: "3: a" }).size).toBe(0);
    const s = (matched: string[], detail: "whole" | "line") => ({ matched, detail });
    const [a, b, c] = [s(["x"], "line"), s(["x"], "whole"), s([], "whole")];
    expect(bestStep([a, b, c])).toBe(b);
    expect(bestStep([])).toBeUndefined();
    expect(wordsOf(" a, b c,, ")).toEqual(["a", "b c"]);
    expect(asksWhereItStarts("Where does it start?")).toBe(true);
    expect(asksWhereItStarts("Where is the restart handled?")).toBe(false);
  });
});
