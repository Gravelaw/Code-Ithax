import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The Python package serves this build (src/codeithax/api/app.py); the wheel ships it.
const outDir = new URL("../../../src/codeithax/webui", import.meta.url).pathname;
// `pnpm dev` talks to a running `codeithax serve`; the server port is in ~/.codeithax/run/server.json.
const server = `http://127.0.0.1:${process.env.CODEITHAX_PORT ?? "7420"}`;

// The dev page's own origin. The server accepts only its own Origin (ADR-18), so the proxy presents
// requests from this page (and only this page) as coming from the server's origin. Any other origin
// passes through unchanged and the server still rejects it.
const devPort = 5173;
const devOrigins = new Set([`http://localhost:${devPort}`, `http://127.0.0.1:${devPort}`]);
type Outgoing = { getHeader(name: string): unknown; setHeader(name: string, value: string): void };
const rewriteOrigin = (req: Outgoing) => {
  if (devOrigins.has(String(req.getHeader("origin")))) req.setHeader("origin", server);
};

export default defineConfig({
  plugins: [react()],
  // One stylesheet for every screen: they share rules, so the order they load in must not depend on the
  // screens opened so far. The first script is the shell and the libraries every screen needs, 630 kB.
  build: { outDir, emptyOutDir: true, sourcemap: false, cssCodeSplit: false, chunkSizeWarningLimit: 700 },
  server: {
    port: devPort,
    strictPort: true,
    proxy: {
      "/api": {
        target: server,
        ws: true,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on("proxyReq", rewriteOrigin);
          proxy.on("proxyReqWs", rewriteOrigin); // WebSocket upgrades (/api/v1/events)
        },
      },
      "/launch": { target: server, changeOrigin: true },
    },
  },
  test: { environment: "jsdom", testTimeout: 15_000, setupFiles: ["./src/test-setup.ts"] },
});
