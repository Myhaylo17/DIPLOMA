import path from "node:path";
import { defineConfig } from "@playwright/test";

/**
 * End-to-end tests run against the real API and a published database. Servers that already run are
 * reused; `E2E_BASE_URL` points the tests at another web server (and starts none).
 */
const external = process.env["E2E_BASE_URL"];
const baseURL = external ?? "http://localhost:5173";
/** The console sender puts every sign-in code here; `e2e/auth.ts` reads them. */
const outbox =
  process.env["E2E_OUTBOX"] ?? path.resolve(import.meta.dirname, "../.claude-tmp/e2e-outbox.jsonl");
process.env["E2E_OUTBOX"] = outbox;

export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/noRealMail.ts",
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
            // Every test signs in from one address, so only the limits per e-mail address stay.
            // Two tests wait for a second code: 30 s instead of 60 (tests/api checks the default).
            // The .env of the developer is not read: no real mail, no buttons of providers.
            env: {
              KPITREE_ENV_FILE: "",
              EMAIL_PROVIDER: "console",
              EMAIL_OUTBOX_FILE: outbox,
              OTP_RESEND_SECONDS: "30",
              OTP_IP_RESEND_SECONDS: "0",
              OTP_IP_MAX_PER_HOUR: "1000",
              LOGIN_IP_MAX_FAILURES: "1000",
            },
          },
          { command: "pnpm dev", url: baseURL, reuseExistingServer: true, timeout: 60_000 },
        ],
      }),
});
