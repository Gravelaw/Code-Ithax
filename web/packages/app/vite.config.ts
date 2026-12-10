import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The Python package serves this build (src/codeithax/api/app.py); the wheel ships it.
const outDir = new URL("../../../src/codeithax/webui", import.meta.url).pathname;
// `pnpm dev` talks to a running `codeithax serve`; the server port is in ~/.codeithax/run/server.json.
const server = `http://127.0.0.1:${process.env.CODEITHAX_PORT ?? "7420"}`;

export default defineConfig({
  plugins: [react()],
  build: { outDir, emptyOutDir: true, sourcemap: false },
  server: {
    proxy: {
      "/api": {
        target: server,
        ws: true,
        changeOrigin: true,
        // The server only accepts its own Origin (ADR-18); the dev proxy is a non-browser client.
        configure: (proxy) => proxy.on("proxyReq", (req) => req.removeHeader("origin")),
      },
      "/launch": { target: server, changeOrigin: true },
    },
  },
  test: { environment: "jsdom", setupFiles: ["./src/test-setup.ts"] },
});
