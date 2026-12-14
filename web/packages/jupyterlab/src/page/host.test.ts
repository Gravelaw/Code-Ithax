// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { followTheme, fromHost } from "./client.ts";

describe("messages from JupyterLab", () => {
  const parent = {};
  const page = { location: { origin: "http://lab.test" }, parent };

  it("are taken only from the parent frame on the page's own origin", () => {
    expect(fromHost({ origin: "http://lab.test", source: parent }, page)).toBe(true);
    expect(fromHost({ origin: "http://evil.test", source: parent }, page)).toBe(false);
    expect(fromHost({ origin: "http://lab.test", source: {} }, page)).toBe(false); // a child frame
    expect(fromHost({ origin: "http://lab.test", source: null }, page)).toBe(false);
  });

  it("are not taken by a page opened on its own, whose parent is itself", () => {
    const alone: { location: { origin: string }; parent: unknown } = {
      location: { origin: "http://lab.test" },
      parent: null,
    };
    alone.parent = alone;
    expect(fromHost({ origin: "http://lab.test", source: alone }, alone)).toBe(false);
  });
});

describe("JupyterLab's theme", () => {
  it("is followed when the person switches it, until stopped", async () => {
    const body = document.createElement("body");
    body.dataset.jpThemeLight = "true";
    const page = { parent: { document: { body } } } as unknown as Window;
    const seen: string[] = [];
    const stop = followTheme(page, (t) => seen.push(t));
    body.dataset.jpThemeLight = "false";
    await Promise.resolve();
    expect(seen).toEqual(["paper", "ink"]);
    stop();
    body.dataset.jpThemeLight = "true";
    await Promise.resolve();
    expect(seen).toEqual(["paper", "ink"]);
  });

  it("is the system's on a page opened on its own", () => {
    const page = {} as { parent: unknown };
    page.parent = page;
    const seen: string[] = [];
    followTheme(page as unknown as Window, (t) => seen.push(t));
    expect(seen).toEqual(["system"]);
  });
});
