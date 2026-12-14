/**
 * The JupyterLab extension end to end (NB-04, NB-05; ADR-65 addenda 2 and 3): a real JupyterLab with the
 * server extension, which starts a real Code-Ithax server and indexes Jupyter's folder on first use.
 */
import { expect, type IJupyterLabPageFixture, test } from "@jupyterlab/galata";

const NOTEBOOK = {
  nbformat: 4,
  nbformat_minor: 5,
  metadata: { kernelspec: { name: "python3", display_name: "Python 3", language: "python" } },
  cells: [
    { cell_type: "markdown", id: "title", metadata: {}, source: ["# Shop"] },
    {
      cell_type: "code",
      id: "load",
      metadata: {},
      execution_count: null,
      outputs: [],
      source: ["from shop import total\n", "\n", "def load():\n", "    return [1, 2, 3]\n"],
    },
    {
      cell_type: "code",
      id: "sum",
      metadata: {},
      execution_count: null,
      outputs: [],
      source: ["print(total(load()))\n"],
    },
  ],
};

test.beforeEach(async ({ page, tmpPath }) => {
  await page.contents.uploadContent(JSON.stringify(NOTEBOOK), "text", `${tmpPath}/shop.ipynb`);
  await page.contents.uploadContent("def total(xs):\n    return sum(xs)\n", "text", `${tmpPath}/shop.py`);
});

/** Clicks a cell's editor (0 is the Markdown title). */
async function enter(page: IJupyterLabPageFixture, index: number) {
  await (await page.notebook.getCellLocator(index))?.locator(".jp-InputArea-editor").click();
}

test("opening a notebook starts nothing; the side panel follows the active cell", async ({ page, tmpPath }) => {
  const asked: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/codeithax/")) asked.push(r.url());
  });
  await page.notebook.openByPath(`${tmpPath}/shop.ipynb`);
  await enter(page, 1);
  await page.waitForTimeout(1500);
  expect(asked).toEqual([]);

  await page.locator('.jp-SideBar.jp-mod-right [data-id="codeithax-side"]').click();
  const side = page.frameLocator("#codeithax-side iframe");
  await expect(side.getByRole("button", { name: "Follow cursor" })).toBeVisible({ timeout: 60_000 });
  await enter(page, 2);
  await expect(side.getByText("cell[sum]", { exact: true }).first()).toBeVisible({ timeout: 30_000 });
  await enter(page, 1);
  await expect(side.getByText("cell[load]", { exact: true }).first()).toBeVisible({ timeout: 30_000 });
});

test("Show in graph on a cell opens the graph and code view on it beside the notebook", async ({ page, tmpPath }) => {
  await page.notebook.openByPath(`${tmpPath}/shop.ipynb`);
  await enter(page, 2);
  // The active cell's toolbar: the others are hidden.
  const show = page.locator('.jp-Cell.jp-mod-active .jp-cell-toolbar [data-command="codeithax:show-in-graph"]');
  // The first press opens the folder, whose first index pass may not have reached the notebook yet.
  await expect(async () => {
    await show.click({ timeout: 5000 });
    await expect(page.locator("#codeithax-main")).toBeVisible({ timeout: 3000 });
  }).toPass({ timeout: 60_000 });
  const main = page.frameLocator("#codeithax-main iframe");
  await expect(main.getByText("cell[sum]", { exact: true }).first()).toBeVisible({ timeout: 30_000 });
  await expect(main.getByRole("radio", { name: "Split" })).toBeChecked();
  // The same panel moves to the next cell shown. (The notebook is narrow now, and JupyterLab hides a
  // cell toolbar that would cover the cell's first line, so the command runs as the palette would.)
  await enter(page, 1);
  await page.evaluate(() => window.jupyterapp.commands.execute("codeithax:show-in-graph"));
  await expect(main.getByText("cell[load]", { exact: true }).first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("#codeithax-main")).toHaveCount(1);
});

test("a cell with open notes shows their count, which opens its notes", async ({ page, tmpPath }) => {
  const ws = (await (await page.request.post("/codeithax/workspace")).json()).id as string;
  const symbol = `py:${tmpPath}/shop.ipynb:cell[load]`;
  await expect(async () => {
    const outline = await page.request.get(`/codeithax/api/v1/ws/${ws}/outline`, {
      params: { path: `${tmpPath}/shop.ipynb` },
    });
    expect(outline.ok()).toBe(true);
  }).toPass({ timeout: 60_000 });
  const added = await page.request.post(`/codeithax/api/v1/ws/${ws}/notes`, {
    data: { symbol_id: symbol, body: "Check the empty list." },
  });
  expect(added.status()).toBe(201);

  await page.notebook.openByPath(`${tmpPath}/shop.ipynb`);
  await expect(page.locator(".cx-jp-notes")).toHaveCount(0); // nothing asked before a view opens
  await page.locator('.jp-SideBar.jp-mod-right [data-id="codeithax-side"]').click();
  const mark = page.locator(".cx-jp-notes");
  await expect(mark).toHaveText("1", { timeout: 30_000 });
  await expect(mark).toHaveAttribute("aria-label", "1 open note: show them");
  await mark.click();
  const main = page.frameLocator("#codeithax-main iframe");
  await expect(main.getByText("Check the empty list.")).toBeVisible({ timeout: 30_000 });
});
