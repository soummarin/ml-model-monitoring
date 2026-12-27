import { defineConfig } from "@playwright/test";

/** Runs against a real stack: start PostgreSQL, the API, the worker and the frontend first. */
export default defineConfig({
  testDir: "e2e",
  timeout: 120_000,
  expect: { timeout: 20_000 },
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:4173",
    screenshot: "only-on-failure",
    launchOptions: process.env.E2E_CHROME
      ? { executablePath: process.env.E2E_CHROME, args: ["--no-sandbox"] }
      : {},
  },
});
