import { expect, test } from "@playwright/test";
import type { RecordingStatusPayload } from "../src/api/types";

// Runs against the real server with a simulator streaming to it (see
// playwright.real.config.ts). Nothing is mocked: every payload the pages
// read here is one the server produced.

/** Long enough for post-analysis: two 2.56 s analysis windows and a margin. */
const RECORDED_SECONDS = 8;

/** The simulator's sensor names and the car spot each belongs on. */
const SENSOR_SPOTS = [
  ["front-left", "front_left_wheel"],
  ["front-right", "front_right_wheel"],
  ["rear-left", "rear_left_wheel"],
  ["rear-right", "rear_right_wheel"],
] as const;

test("real server: record a simulated drive, then read its diagnosis in History", async ({
  page,
  baseURL,
}) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(`pageerror: ${error.message}`));
  page.on("console", (message) => {
    if (message.type() === "error") {
      problems.push(`console.error: ${message.text()}`);
    }
  });

  expect(
    baseURL,
    "no server address; run this through `make test-e2e-browser`",
  ).toBeTruthy();
  await page.goto("/");
  await expect(page.locator("#dashboardView")).toBeVisible();

  // The simulator's four sensors and its GPS speed arrive over the live
  // WebSocket. Setup's last step sends the user to place them on the car.
  await page
    .getByRole("button", { name: "Place 4 sensors" })
    .first()
    .click({ timeout: 30_000 });
  await expect(page.locator("#sensorsTab")).toBeVisible();
  for (const [name, code] of SENSOR_SPOTS) {
    await page.locator(".sensor-chip", { hasText: name }).click();
    const spot = page.locator(`.car-spot[data-code="${code}"]`);
    await spot.click();
    await expect(spot).toHaveAttribute("data-sensor-id", /.+/);
  }

  // Start unlocks once the server calls the setup ready.
  await page.locator("#tab-dashboard").click();
  const start = page.locator("#startLoggingBtn");
  await expect(start).toBeEnabled({ timeout: 30_000 });
  await start.click();
  await expect(page.locator("#stopLoggingBtn")).toBeVisible();

  await expect
    .poll(
      async () => {
        const response = await page.request.get("/api/recording/status");
        const status = (await response.json()) as RecordingStatusPayload;
        return status.elapsed_s ?? 0;
      },
      { timeout: 30_000 },
    )
    .toBeGreaterThan(RECORDED_SECONDS);
  await page.locator("#stopLoggingBtn").click();
  await expect(start).toBeVisible();

  await page.locator("#tab-history").click();
  await expect(page.locator("#historyView")).toBeVisible();
  // The simulator shakes the rear-left wheel; the list names it once the
  // server has analysed the run.
  const run = page.getByRole("button", {
    name: /Open diagnosis: .*Rear-left wheel/,
  });
  await expect(run).toBeVisible({ timeout: 60_000 });
  await run.click();

  // The run's analysis, as the server stored it: the owner verdict and the
  // car diagram that places the sensors by their location codes.
  const details = page.locator(".history-details-card");
  await expect(details.locator(".history-owner__headline")).toBeVisible({
    timeout: 60_000,
  });
  await expect(details.locator(".history-car")).toBeVisible();
  await expect(details.locator(".history-car__marker")).not.toHaveCount(0);

  await expect(page.locator("#appErrorBanner")).toBeHidden();
  expect(problems).toEqual([]);
});
