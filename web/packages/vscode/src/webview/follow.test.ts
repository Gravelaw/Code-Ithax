import { describe, expect, it } from "vitest";
import { destination, isHostMessage, onHostMessage, themeFor } from "./follow.ts";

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

  it("switches workspace and screen for a show, leaves bridge answers to the bridge, and stops following when off", () => {
    const went: string[] = [];
    let following = true;
    let bridged = 0;
    const panel = {
      bridge: { receive: (m: unknown) => (m as { kind?: string }).kind === "fetch" && ++bridged > 0 },
      location: () => graph,
      following: () => following,
      choose: (ws: string) => went.push(`ws ${ws}`),
      push: (to: string) => went.push(to),
    };
    expect(onHostMessage({ kind: "fetch", id: 1, status: 200 }, panel)).toBeNull();
    expect(bridged).toBe(1);
    onHostMessage({ kind: "show", ws: "w2", to: "/stats" }, panel);
    onHostMessage({ kind: "follow", ws: "w1", symbol: "b" }, panel);
    following = false;
    expect(onHostMessage({ kind: "follow", ws: "w1", symbol: "c" }, panel)).toBeNull();
    expect(onHostMessage({ kind: "nonsense" }, panel)).toBeNull();
    expect(went).toEqual(["ws w2", "/stats", "ws w1", "/explorer?tab=history&zoom=file&symbol=b"]);
  });
});
