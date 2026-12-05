import type { RecordingStatusPayload } from "../src/api/types";
import {
  activeCarSettings,
  bootLiveDashboard,
  buildCaptureReadiness,
  expect,
  fulfillJson,
  installCommonRoutes,
  installFakeWebSocket,
  liveSensor,
  openHistoryTab,
  recordingStatus,
  test,
} from "./smoke.helpers";

test.describe.configure({ timeout: 20_000 });

test("critical journey: live dashboard records and opens History", async ({
  page,
}) => {
  let startCalls = 0;
  let stopCalls = 0;
  let status = recordingStatus({
    capture_readiness: buildCaptureReadiness({
      isReady: true,
      sensors: {
        state: "pass",
        reasonKey: "sensors_ready",
        details: { live_sensor_count: 1 },
      },
      reference: { state: "pass", reasonKey: "reference_ready" },
      speed: {
        state: "pass",
        reasonKey: "speed_stable",
        details: { dwell_elapsed_s: 8 },
      },
    }),
  });

  await installCommonRoutes(page, {
    locations: [{ code: "front_left_wheel", label: "Front Left Wheel" }],
    runs: [
      {
        run_id: "run-001",
        status: "complete",
        start_time_utc: "2026-01-01T00:00:00Z",
        start_time_unverified: false,
        interrupted: false,
        created_at: "2026-01-01T00:00:00Z",
        raw_sample_count: 12080,
      },
    ],
    settingsHandler: activeCarSettings,
  });
  await page.route("**/api/recording/start", async (route) => {
    startCalls += 1;
    status = {
      ...status,
      enabled: true,
      run_id: "run-001",
      start_time_utc: new Date(Date.now() - 30_000).toISOString(),
      samples_written: 24,
      raw_samples_written: 9600,
      last_completed_run_id: null,
    };
    await fulfillJson<RecordingStatusPayload>(route, status);
  });
  await page.route("**/api/recording/stop", async (route) => {
    stopCalls += 1;
    status = {
      ...status,
      enabled: false,
      run_id: null,
      analysis_in_progress: true,
      start_time_utc: null,
      last_completed_run_id: "run-001",
    };
    await fulfillJson<RecordingStatusPayload>(route, status);
  });
  await page.route("**/api/recording/status", async (route) => {
    await fulfillJson<RecordingStatusPayload>(route, status);
  });

  await installFakeWebSocket(page, {
    payload: {
      server_time: new Date().toISOString(),
      sensors: [
        liveSensor("001122334455", {
          name: "Front Left",
          location_code: "front_left_wheel",
        }),
      ],
      spectra: {
        sensors: {
          "001122334455": {
            freq: [1, 2, 3],
            combined_spectrum_amp_g: [0.1, 0.2, 0.15],
            peak_mg: 100,
            strength_metrics: {
              vibration_strength_db: 12,
              peak_amp_g: 0.2,
              noise_floor_amp_g: 0.01,
              strength_bucket: null,
              top_peaks: [],
            },
          },
        },
      },
    },
  });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "VibeSensor" })).toBeVisible();
  await expect(page.locator("#liveConnectedSensors [data-value]")).toHaveText(
    "1 / 1",
  );
  await expect(page.locator("#liveActiveCar [data-value]")).toHaveText(
    "Test Hatch",
  );

  await page.locator("#startLoggingBtn").click();
  await expect(page.locator("#liveRecordingState [data-value]")).toHaveText(
    "Recording",
  );
  // The raw samples stored, under History's label for the same count.
  await expect(page.locator("#loggingSamples")).toContainText("Raw samples");
  await expect(page.locator("#loggingSamples [data-value]")).toHaveText(
    "9,600",
  );
  await page.locator("#stopLoggingBtn").click();
  await expect(page.locator("#liveRecordingState [data-value]")).toHaveText(
    "Processing",
  );
  await page
    .locator("#loggingSummary")
    .getByRole("button", { name: "Open History" })
    .click();
  await expect(page.locator("#tab-history")).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(page.locator("#historyView")).toBeVisible();
  await expect(
    page.locator('#historyTableBody [data-run-row="1"][data-run="run-001"]'),
  ).toContainText("1 Jan 00:00");
  await expect.poll(() => startCalls).toBe(1);
  await expect.poll(() => stopCalls).toBe(1);
});

test("critical journey: History empty state returns users to Live", async ({
  page,
}) => {
  await bootLiveDashboard(page, { settingsHandler: activeCarSettings });

  await openHistoryTab(page);
  const emptyState = page.locator("#historyTableBody .empty-state");
  await expect(emptyState).toContainText("Capture the first run from Live.");
  await emptyState.getByRole("button", { name: "Go to Live" }).click();
  await expect(page.locator("#tab-dashboard")).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(page.locator("#dashboardView")).toBeVisible();
});
