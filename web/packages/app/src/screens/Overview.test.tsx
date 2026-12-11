import { createApiClient } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";

function setup() {
  const requests: URL[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    requests.push(url);
    const n = (id: string) => ({ id, files: 2, symbols: 9, external_in: 0, external_out: 0 });
    const body = (() => {
      if (url.pathname === "/api/v1/hello") return { version: "0.1.0" };
      if (url.pathname === "/api/v1/ws") return [{ id: "w1", name: "shapes", root: "/s", watch: "off" }];
      if (url.pathname === "/api/v1/ws/w1/graph/modules")
        return url.searchParams.get("level") === "file"
          ? {
              path_prefix: url.searchParams.get("prefix") ?? "",
              level: "file",
              // The server lists every file under the prefix, at any depth.
              nodes: [n("setup.py"), n("app/api/routes.py"), n("app/api/v2/views.py")].filter((x) =>
                x.id.startsWith(url.searchParams.get("prefix") ?? ""),
              ),
              edges: [],
              truncated: ["app", "app/api"].includes(url.searchParams.get("prefix") ?? ""),
            }
          : {
              path_prefix: url.searchParams.get("prefix") ?? "",
              level: "folder",
              nodes: [n("."), n("app/api"), n("app/core")],
              edges: [
                { src: "app/api", dst: "app/core", kind: "calls", count: 5 },
                { src: "app/api", dst: "app/core", kind: "imports", count: 2 },
              ],
              truncated: url.searchParams.get("prefix") === "app",
            };
      return {};
    })();
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App
        api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })}
        history={createMemoryHistory({ initialEntries: ["/overview"] })}
      />
    </QueryClientProvider>,
  );
  return requests;
}

afterEach(cleanup);

describe("overview", () => {
  it("draws folders, lists the same dependencies as a table, and drills into a folder", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await screen.findByRole("button", { name: "app/api: 2 files, 9 symbols" });
    expect(screen.getByRole("figure", { name: "Dependencies between folders" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    const row = screen.getByRole("row", { name: /app\/api app\/core calls, imports 7/ });
    expect(row).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Show as graph" }));
    await user.click(screen.getByRole("radio", { name: "High only" }));
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/modules"))
          .at(-1)
          ?.searchParams.get("min_confidence"),
      ).toBe("high"),
    );
    await user.click(await screen.findByRole("button", { name: "app/api: 2 files, 9 symbols" }));
    await waitFor(() => {
      const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
      expect([last?.searchParams.get("prefix"), last?.searchParams.get("level")]).toEqual(["app/api", "file"]);
    });
    const path = screen.getByRole("navigation", { name: "Path" });
    expect(within(path).getByRole("button", { name: "api" })).toBeTruthy();
    expect(await screen.findByRole("button", { name: "app/api/routes.py: 2 files, 9 symbols" })).toBeTruthy();
    // An opened folder box lists its own files, as the box counts them, not those of its subfolders.
    expect(screen.queryByRole("button", { name: /app\/api\/v2\/views.py/ })).toBeNull();
    expect(
      requests
        .filter((u) => u.pathname.endsWith("/modules"))
        .at(-1)
        ?.searchParams.get("limit"),
    ).toBe("2000");
    expect(screen.getByText(/This folder has more than 2000 files below it/).textContent).not.toMatch(/deeper path/);
    // A file graph with no edges says so in table view.
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    expect(screen.getByText("No dependencies between these files.")).toBeTruthy();
    // "Project" steps back to the folder overview of the whole project.
    await user.click(within(path).getByRole("button", { name: "Project" }));
    await waitFor(() => {
      const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
      expect([last?.searchParams.get("prefix"), last?.searchParams.get("level")]).toEqual(["", "folder"]);
    });
    expect(screen.getByRole("radio", { name: "Folders" }).getAttribute("aria-checked")).toBe("true");
  });

  it("opens the root folder as the files directly in the project root", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await user.click(await screen.findByRole("button", { name: ".: 2 files, 9 symbols" }));
    expect(await screen.findByRole("button", { name: "setup.py: 2 files, 9 symbols" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /app\/api\/routes.py/ })).toBeNull();
    expect(within(screen.getByRole("navigation", { name: "Path" })).getByText("/ files in the root")).toBeTruthy();
    const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
    expect([last?.searchParams.get("prefix"), last?.searchParams.get("level")]).toEqual(["", "file"]);
  });

  it("shows the folders under a typed path, and words the truncation note for the view", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await screen.findByRole("button", { name: "app/api: 2 files, 9 symbols" });
    await user.type(screen.getByRole("textbox", { name: "Folder path" }), "/app/");
    await user.click(screen.getByRole("button", { name: "Show" }));
    await waitFor(() => {
      const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
      expect([last?.searchParams.get("prefix"), last?.searchParams.get("level")]).toEqual(["app", "folder"]);
    });
    expect(within(screen.getByRole("navigation", { name: "Path" })).getByRole("button", { name: "app" })).toBeTruthy();
    expect(
      await screen.findByText(/Only the 3 folders with the most symbols are shown\. Open a folder in the path/),
    ).toBeTruthy();
    // At file level there are no folder boxes on screen, so the note says how to reach them.
    await user.click(screen.getByRole("radio", { name: "Files" }));
    expect(
      await screen.findByText(
        "Only the 2 files with the most symbols are shown. Switch to Folders, or type a folder path above, and open a folder box to see the files in it.",
      ),
    ).toBeTruthy();
  });
});
