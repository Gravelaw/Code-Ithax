import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// Tests run outside VS Code: `vscode` is a small fake that records what the extension registers.
export default defineConfig({
  resolve: { alias: { vscode: fileURLToPath(new URL("./src/testing/vscode.ts", import.meta.url)) } },
});
