import { createApiClient } from "@codeithax/api-client";
import { useChosenWorkspace } from "@codeithax/ui-core/workspace.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it } from "vitest";
import { App } from "./App.tsx";
import { STEPS, useTutorial } from "./shell/tutorial.ts";

const MINE = { id: "w1", name: "billing", root: "/src/billing", counts: {} };
const SHOP = { id: "s1", name: "tinyshop", root: "/home/me/.codeithax/sample/tinyshop", counts: {} };

/** The app with `open` workspaces; opening the sample adds it. `notes` is how many the sample has. */
function renderApp({ open = [MINE], sample = 200, notes = { count: 0 } } = {}) {
  const workspaces = [...open];
  const asked: string[] = [];
  const fetch = (async (req: Request) => {
    const { pathname } = new URL(req.url);
    asked.push(`${req.method} ${pathname}`);
    let status = 200;
    let body: unknown;
    if (pathname === "/api/v1/hello") body = { version: "0.1.0", api_version: "1.0" };
    else if (pathname === "/api/v1/ws") body = workspaces;
    else if (pathname === "/api/v1/sample") {
      status = sample;
      body = status === 200 ? SHOP : { status, detail: "this install has no sample project" };
      if (status === 200 && !workspaces.includes(SHOP)) workspaces.push(SHOP);
    } else if (pathname === "/api/v1/ws/s1/notes") body = { items: [], total: notes.count };
    else {
      status = 404;
      body = { status: 404 };
    }
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: ["/settings"] });
  render(
    <QueryClientProvider client={client}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { asked, client, history };
}

const reset = () => {
  localStorage.clear();
  useTutorial.setState(useTutorial.getInitialState(), true);
  useChosenWorkspace.setState({ chosen: undefined });
};
beforeEach(reset);
afterEach(() => {
  cleanup();
  reset();
});

const card = () => screen.findByRole("complementary", { name: "Tutorial" });
const press = async (name: string) => userEvent.click(within(await card()).getByRole("button", { name }));
const startFromHelp = async () => {
  await userEvent.click(await screen.findByRole("button", { name: "Help" }));
  await userEvent.click(await screen.findByRole("button", { name: "Start the short tutorial" }));
};

it("is offered once, and a No is kept", async () => {
  const { asked } = renderApp();
  expect((await card()).textContent).toContain("New to Code-Ithax?");
  await press("No thanks");
  expect(screen.queryByRole("complementary", { name: "Tutorial" })).toBeNull();
  expect(JSON.parse(localStorage.getItem("codeithax.tutorial") ?? "{}").state.state).toBe("off");
  expect(asked).not.toContain("POST /api/v1/sample");
});

it("is offered with no workspace open, and opens the sample", async () => {
  const { history } = renderApp({ open: [] });
  await press("Start the tutorial");
  await waitFor(async () => expect((await card()).textContent).toContain("Step 1 of 5"));
  expect(history.location.pathname).toBe("/explorer");
  expect((await screen.findByRole("navigation", { name: "Location" })).textContent).toContain("tinyshop");
});

it("sees each step done in the app, says what is shown then, and ends with a note", async () => {
  const notes = { count: 2 };
  const { client, history } = renderApp({ notes });
  await press("Start the tutorial");
  for (const [i, step] of STEPS.entries()) {
    await waitFor(async () => expect((await card()).textContent).toContain(step.ask));
    expect(within(await card()).queryByRole("button", { name: "Next" })).toBeNull();
    expect(document.activeElement?.textContent).toBe(step.title);
    await userEvent.click(within(await card()).getByRole("link", { name: "Take me there" }));
    if (i === STEPS.length - 1) {
      // Going there is not enough: the note has to be written.
      expect(history.location.search).toContain("tab=notes");
      await waitFor(() => expect(useTutorial.getState().notesBefore).toBe(2));
      expect((await card()).textContent).toContain(step.ask);
      (document.activeElement as HTMLElement).blur(); // as when Add note is replaced by an empty form
      notes.count = 3;
      await act(() => client.invalidateQueries({ queryKey: ["notes"] }));
    }
    await waitFor(async () => expect((await card()).textContent).toContain(`Done. ${step.seen}`));
    // The link that was pressed is gone: the keyboard goes on at Next. Not after the note, which is the person's work.
    if (i < STEPS.length - 1) expect(document.activeElement?.textContent).toBe("Next");
    else expect(document.activeElement).toBe(document.body);
    // What was seen stays while the person looks around.
    await act(() => history.push("/settings"));
    expect((await card()).textContent).toContain(step.seen);
    await press("Next");
  }
  expect((await card()).textContent).toContain("That’s the tutorial");
  await press("Finish");
  expect(screen.queryByRole("complementary", { name: "Tutorial" })).toBeNull();
});

it("leaves the focus alone when a step is done in the app itself", async () => {
  const { history } = renderApp();
  await press("Start the tutorial");
  await waitFor(async () => expect((await card()).textContent).toContain("Step 1 of 5"));
  const help = screen.getByRole("button", { name: "Help" });
  help.focus();
  await act(() => history.push("/overview"));
  expect((await card()).textContent).toContain("Done. ");
  expect(document.activeElement).toBe(help);
  help.blur(); // nothing has the focus: still not the card's to take
  await press("Next");
  (document.activeElement as HTMLElement).blur();
  await act(() => history.push("/explorer?symbol=py%3Atinyshop%2Fcart.py%3ACart.total"));
  expect((await card()).textContent).toContain("Done. ");
  expect(document.activeElement).toBe(document.body);
});

it("goes on at the first step's title when started again from a later one", async () => {
  useTutorial.setState({ state: "on", ws: "s1", step: 2 });
  renderApp(); // the sample is no longer open
  await press("Start it again");
  await waitFor(async () => expect((await card()).textContent).toContain("Step 1 of 5"));
  await waitFor(() => expect(document.activeElement?.textContent).toBe(STEPS[0]?.title));
});

it("leaves the focus alone once the person has moved it out of the card", async () => {
  renderApp({ open: [SHOP], sample: 404 });
  await press("Start the tutorial"); // fails, so the button stays
  await screen.findByRole("alert");
  const help = screen.getByRole("button", { name: "Help" });
  act(() => help.focus());
  act(() => help.blur());
  act(() => useTutorial.getState().start("s1"));
  expect((await card()).textContent).toContain("Step 1 of 5");
  expect(document.activeElement).toBe(document.body);
});

it("waits while another project is shown, and leads back", async () => {
  const { history } = renderApp();
  await press("Start the tutorial");
  await waitFor(async () => expect((await card()).textContent).toContain("Step 1 of 5"));
  act(() => useChosenWorkspace.getState().choose("w1"));
  await act(() => history.push("/explorer?symbol=py%3Abilling.py%3Apay"));
  expect((await card()).textContent).toContain("The tutorial is on the sample project");
  await press("Go back to it");
  await waitFor(() => expect(history.location.search).toBe("")); // tinyshop has no billing.py
  expect(history.location.pathname).toBe("/explorer");
  expect((await card()).textContent).toContain("Step 1 of 5");
  expect(document.activeElement?.textContent).toBe(STEPS[0]?.title);
  await press("End the tutorial");
  expect(screen.queryByRole("complementary", { name: "Tutorial" })).toBeNull();
});

it("starts from Help after it was declined, and says why when it cannot", async () => {
  renderApp({ sample: 404 });
  await press("No thanks");
  await startFromHelp();
  expect((await screen.findByRole("alert")).textContent).toContain("Could not open the sample project");
  await press("Close");
  expect(screen.queryByRole("alert")).toBeNull();
});

it("leaves no error behind after a No", async () => {
  renderApp({ sample: 404 });
  await press("Start the tutorial");
  await screen.findByRole("alert");
  await press("No thanks");
  expect(screen.queryByRole("complementary", { name: "Tutorial" })).toBeNull();
});

it.each([
  ["a step", 1, "Step 2 of 5"],
  ["the last card", STEPS.length, "That’s the tutorial"],
])("says on %s that it could not start again", async (_, step, shown) => {
  useTutorial.setState({ state: "on", ws: "s1", step });
  renderApp({ open: [SHOP], sample: 404 });
  await startFromHelp();
  expect((await screen.findByRole("alert")).textContent).toContain("Could not open the sample project");
  expect((await card()).textContent).toContain(shown);
});
