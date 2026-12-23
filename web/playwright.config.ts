import { defineConfig } from "@playwright/test";

/**
 * End-to-end tests run against the real API and a published database. Servers that already run are
 * reused; `E2E_BASE_URL` points the tests at another web server (and starts none).
 */
const external = process.env["E2E_BASE_URL"];
const baseURL = external ?? "http://localhost:5173";

export default defineConfig({
  testDir: "./e2e",
  // Artifacts stay in the one allowed place for temporary files (CLAUDE.md, file system rule).
  outputDir: "../.claude-tmp/playwright",
  fullyParallel: true,
  forbidOnly: Boolean(process.env["CI"]),
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL,
    browserName: "chromium",
    viewport: { width: 1440, height: 900 },
    reducedMotion: "reduce",
    trace: "retain-on-failure",
  },
  ...(external
    ? {}
    : {
        webServer: [
          {
            command: "uv run kpitree-api",
            cwd: "..",
            url: "http://127.0.0.1:8000/api/v1/health",
            reuseExistingServer: true,
            timeout: 60_000,
          },
          { command: "pnpm dev", url: baseURL, reuseExistingServer: true, timeout: 60_000 },
        ],
      }),
});
