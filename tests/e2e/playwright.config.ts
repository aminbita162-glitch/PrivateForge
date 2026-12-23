import { defineConfig } from "@playwright/test";

// E2E suite (Phase 8 D7): runs inside the pinned Playwright image, against the
// CORE stack with PF_ENV=test and the mock provider behind the real Caddy.
// Workers are serialized because the specs build on each other (bootstrap ->
// enrollment -> chat branches); auto-waiting locators only, no time-based waits.
const baseURL = process.env.PF_BASE_URL ?? "https://caddy:8443";

export default defineConfig({
  testDir: "specs",
  outputDir: "test-results",
  timeout: 45_000,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL,
    ignoreHTTPSErrors: true,
    serviceWorkers: "block",
    screenshot: "off",
    trace: "retain-on-failure",
    actionTimeout: 15_000,
  },
});