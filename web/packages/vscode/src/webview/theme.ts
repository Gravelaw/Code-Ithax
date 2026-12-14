/** ui-core's theme for VS Code's: the body's `vscode-dark` or `vscode-high-contrast` class is Ink,
 * anything else Paper. */
export function themeFor(bodyClass: string): "ink" | "paper" {
  const classes = bodyClass.split(/\s+/);
  return classes.includes("vscode-dark") || classes.includes("vscode-high-contrast") ? "ink" : "paper";
}
