import { defineConfig, devices } from "@playwright/test";

// The real-server journey: the built UI as the server serves it, no mocks.
// `make test-e2e-browser` starts that server (and a simulator) through the
// pytest e2e harness and passes its address in VIBESENSOR_BASE_URL.
export default defineConfig({
  testDir: "tests",
  testMatch: ["real_server.*.ts"],
  outputDir: "test-results/playwright-real",
  timeout: 90_000,
  forbidOnly: true,
  workers: 1,
  use: {
    baseURL: process.env.VIBESENSOR_BASE_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "laptop-light",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1280, height: 800 },
        colorScheme: "light",
      },
    },
  ],
});
