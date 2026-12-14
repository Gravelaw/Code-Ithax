// Galata's settings with JupyterLab started from this repository's environment (uv), on Galata's port.
import { createRequire } from "node:module";
import type { PlaywrightTestConfig } from "@playwright/test";

// Galata's config module is CommonJS with no types for its value.
const baseConfig = createRequire(import.meta.url)("@jupyterlab/galata/lib/playwright-config") as PlaywrightTestConfig;

export default {
  ...baseConfig,
  testDir: "tests",
  timeout: 120_000,
  retries: 0,
  use: { ...baseConfig.use, trace: "off" },
  webServer: {
    command: "uv run --project ../../.. jupyter lab --config jupyter_server_test_config.py",
    url: "http://localhost:8888/lab",
    timeout: 120_000,
    reuseExistingServer: false,
  },
} satisfies PlaywrightTestConfig;
