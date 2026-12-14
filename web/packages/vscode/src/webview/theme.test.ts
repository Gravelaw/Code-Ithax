import { describe, expect, it } from "vitest";
import { themeFor } from "./theme.ts";

describe("the panel's theme", () => {
  it("is Ink for VS Code's dark and high-contrast themes, Paper for the rest", () => {
    expect(themeFor("vscode-body vscode-dark")).toBe("ink");
    expect(themeFor("vscode-high-contrast")).toBe("ink");
    expect(themeFor("vscode-high-contrast-light")).toBe("paper");
    expect(themeFor("vscode-light")).toBe("paper");
  });
});
