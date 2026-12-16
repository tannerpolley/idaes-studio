import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 180_000,
  expect: { timeout: 15_000 },
  outputDir: "/tmp/s9-playwright-results",
  use: {
    actionTimeout: 10000,
    browserName: "chromium",
    viewport: { width: 1440, height: 900 },
  },
});
