import { describe, expect, it } from "vitest";
import { destination, isHostMessage, themeFor } from "./follow.ts";

describe("where the panel goes", () => {
  const graph = { pathname: "/explorer", search: { symbol: "a", tab: "history", zoom: "file" } };
  it("goes where a command says, and follows the cursor only on the graph while following", () => {
    expect(destination({ kind: "show", ws: "w1", to: "/impact?symbol=b" }, graph, false)).toBe("/impact?symbol=b");
    expect(destination({ kind: "follow", ws: "w1", symbol: "py:m.py:b" }, graph, true)).toBe(
      "/explorer?tab=history&zoom=file&symbol=py%3Am.py%3Ab",
    );
    expect(destination({ kind: "follow", ws: "w1", symbol: "b" }, graph, false)).toBeNull();
    expect(destination({ kind: "follow", ws: "w1", symbol: "a" }, graph, true)).toBeNull(); // already there
    expect(destination({ kind: "follow", ws: "w1", symbol: "b" }, { pathname: "/tests", search: {} }, true)).toBeNull();
  });

  it("knows the host's messages and VS Code's dark themes", () => {
    expect(isHostMessage({ kind: "follow", ws: "w1", symbol: "a" })).toBe(true);
    expect(isHostMessage({ kind: "show", ws: "w1" })).toBe(false);
    expect(isHostMessage({ kind: "fetch", id: 1 })).toBe(false);
    expect(themeFor("vscode-body vscode-dark")).toBe("ink");
    expect(themeFor("vscode-high-contrast")).toBe("ink");
    expect(themeFor("vscode-high-contrast-light")).toBe("paper");
    expect(themeFor("vscode-light")).toBe("paper");
  });
});
