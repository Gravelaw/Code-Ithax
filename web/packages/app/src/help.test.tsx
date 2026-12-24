import { createApiClient } from "@codeithax/api-client";
import { useLayout } from "@codeithax/ui-core/theme.ts";
import { HELP } from "@codeithax/ui-core/views/help/words.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it } from "vitest";
import { App } from "./App.tsx";

function renderAt(at: string) {
  const answers: Record<string, unknown> = {
    "/api/v1/hello": { version: "0.1.0", api_version: "1.0" },
    "/api/v1/ws": [{ id: "w1", name: "billing", root: "/src/billing", counts: {} }],
  };
  const fetch = (async (req: Request) => {
    const body = answers[new URL(req.url).pathname];
    return new Response(JSON.stringify(body ?? { status: 404 }), {
      status: body ? 200 : 404,
      headers: { "content-type": "application/json" },
    });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [at] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return history;
}

afterEach(() => {
  cleanup();
  useLayout.getState().setNav("side");
  localStorage.clear();
});

const flows = () => HELP.Flows?.what ?? "missing";

// First in this file: a tip shown a moment ago, by another test, makes the next one show with no delay.
it("shows a tip to a pointer that rests on a link, and keeps it while the pointer is on the tip", async () => {
  renderAt("/settings");
  const link = await screen.findByRole("link", { name: "Flows" });
  const user = userEvent.setup();
  await user.pointer([{ target: document.body }, { target: link }]);
  expect(screen.queryByRole("tooltip")).toBeNull(); // passing over shows nothing
  const tip = await screen.findByRole("tooltip");
  await user.hover(tip);
  await new Promise((r) => setTimeout(r, 500));
  expect(screen.queryByRole("tooltip")).toBe(tip);
  await user.unhover(tip);
  await waitFor(() => expect(screen.queryByRole("tooltip")).toBeNull());
});

it("has help for every screen in the navigation, and for nothing else", async () => {
  renderAt("/stats");
  const nav = await screen.findByRole("navigation", { name: "Screens" });
  await userEvent.click(within(nav).getByRole("button", { name: /^Keep/ }));
  const names = within(nav)
    .getAllByRole("link")
    .map((a) => a.textContent);
  // Impact is the second part of Changes, not a link of its own (Shell, "also").
  expect([...names, "Impact"].sort()).toEqual(Object.keys(HELP).sort());
});

it("says what a screen is for when its name in the navigation takes the keyboard's focus", async () => {
  renderAt("/settings");
  const link = await screen.findByRole("link", { name: "Flows" });
  expect(screen.queryByRole("tooltip")).toBeNull();
  const user = userEvent.setup();
  while (document.activeElement !== link) await user.tab();
  expect((await screen.findByRole("tooltip")).textContent).toBe(flows());
  expect(link.getAttribute("aria-describedby")).toBe(screen.getByRole("tooltip").id);
});

it("explains a screen's words behind the ? beside its title, which is not part of the title", async () => {
  renderAt("/flows");
  await userEvent.click(await screen.findByRole("button", { name: "What is Flows?" }));
  const about = screen.getByRole("dialog", { name: "About Flows" });
  expect(about.textContent).toContain(flows());
  expect(within(about).getByText("Starting point")).toBeTruthy();
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Flows");
});

it("opens Help from the top bar at the screen shown, and from the command palette", async () => {
  renderAt("/flows");
  await userEvent.click(await screen.findByRole("button", { name: "Help" }));
  let help = await screen.findByRole("dialog", { name: "Help" });
  expect([...help.querySelectorAll("details[open] strong")].map((s) => s.textContent)).toEqual(["Flows"]);
  for (const { what } of Object.values(HELP)) expect(help.textContent).toContain(what);
  await userEvent.click(within(help).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await userEvent.keyboard("{Control>}k{/Control}help");
  await userEvent.click(await screen.findByRole("menuitem", { name: /^Help/ }));
  help = await screen.findByRole("dialog", { name: "Help" });
  expect(within(help).getByText("Reading mode: the open function on its own. Esc goes back.")).toBeTruthy();
});

it("says what a screen is for in the menu bar too, on a link and in the Project menu", async () => {
  useLayout.getState().setNav("top");
  renderAt("/settings");
  const link = await screen.findByRole("link", { name: "Flows" });
  const user = userEvent.setup();
  while (document.activeElement !== link) await user.tab();
  expect((await screen.findByRole("tooltip")).textContent).toBe(flows());
  await user.click(screen.getByRole("button", { name: /^Project/ }));
  const jobs = await screen.findByRole("menuitem", { name: "Jobs" });
  const described = jobs.getAttribute("aria-describedby")?.split(" ") ?? [];
  expect(described.map((id) => document.getElementById(id)?.textContent)).toContain(HELP.Jobs?.what);
});

it("has the ? in the Explorer's toolbar while a symbol is open, and keeps the Explorer's keys out of help", async () => {
  const history = renderAt("/explorer?symbol=py%3Aa.py%3Af");
  await userEvent.click(await screen.findByRole("button", { name: "What is Explorer?" }));
  expect((await screen.findByRole("dialog", { name: "About Explorer" })).textContent).toContain("Called by");
  await userEvent.keyboard("r");
  expect(history.location.pathname).toBe("/explorer");
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await userEvent.click(screen.getByRole("button", { name: "Help" }));
  await screen.findByRole("dialog", { name: "Help" });
  await userEvent.keyboard("r");
  expect(history.location.pathname).toBe("/explorer");
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await userEvent.keyboard("r"); // the key itself still works
  await waitFor(() => expect(history.location.pathname).toBe("/read"));
});
