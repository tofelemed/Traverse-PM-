import { defineConfig, devices } from "@playwright/test";

/**
 * The way of an alert through an installation that runs (`make test-live`): nothing is stood in
 * for. One attempt only: a journey that needs a second one is broken for the user as well.
 */
export default defineConfig({
  testDir: "e2e-live",
  timeout: 300_000,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 900 },
    baseURL: process.env.PMP_LIVE_URL ?? "https://localhost",
    ignoreHTTPSErrors: true, // a trial installation has a certificate of its own
    trace: "retain-on-failure",
    launchOptions: process.env.PMP_E2E_CHROMIUM
      ? { executablePath: process.env.PMP_E2E_CHROMIUM }
      : {},
  },
});
