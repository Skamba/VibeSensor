import type { Page } from "@playwright/test";

import {
  activeCarSettings,
  bootLiveDashboard,
  buildCaptureReadiness,
  expect,
  fulfillJson,
  fulfillSensorAction,
  installCommonRoutes,
  type LiveSensorFixture,
  liveSensor,
  openSensorsTab,
  recordingStatus,
  test,
} from "./smoke.helpers";
import type { RecordingStatusPayload } from "../src/api/types";
import {
  EXPECTED_SCHEMA_VERSION,
  type WsSpectrumSeries,
} from "../src/contracts/ws_payload_types";

test.describe.configure({ timeout: 20_000 });

const FREQ = Array.from({ length: 64 }, (_, index) => 2 + index);

function spectrumSeries(
  peakHz: number,
  peakAmp: number,
  db: number,
): WsSpectrumSeries {
  return {
    freq: FREQ,
    combined_spectrum_amp_g: FREQ.map((hz) =>
      hz === peakHz ? peakAmp : 0.002 + (hz % 5) * 0.0005,
    ),
    peak_mg: peakAmp * 3740,
    strength_metrics: {
      vibration_strength_db: db,
      peak_amp_g: peakAmp,
      noise_floor_amp_g: 0.002,
      strength_bucket: null,
      top_peaks: [
        {
          hz: peakHz,
          amp: peakAmp,
          vibration_strength_db: db,
          strength_bucket: null,
        },
      ],
    },
  };
}

function sensor(
  id: string,
  name: string,
  locationCode: string,
): LiveSensorFixture {
  return liveSensor(id, { name, location_code: locationCode });
}

// An active car and ready capture readiness: the order bands can draw.
async function installReadyDashboardRoutes(page: Page): Promise<void> {
  await installCommonRoutes(page, { settingsHandler: activeCarSettings });
  await page.route("**/api/recording/status", async (route) => {
    await fulfillJson<RecordingStatusPayload>(
      route,
      recordingStatus({
        capture_readiness: buildCaptureReadiness({
          isReady: true,
          sensors: { state: "pass", reasonKey: "sensors_ready" },
          reference: { state: "pass", reasonKey: "reference_ready" },
          speed: { state: "pass", reasonKey: "speed_stable" },
        }),
      }),
    );
  });
}

/** Counts canvas pixels that differ from the top-left background pixel. */
async function paintedPixelCount(page: Page): Promise<number> {
  return await page.locator("#specChart canvas").evaluate((element) => {
    const canvas = element as HTMLCanvasElement;
    const ctx = canvas.getContext("2d");
    if (!ctx || canvas.width === 0 || canvas.height === 0) {
      return 0;
    }
    const { data } = ctx.getImageData(0, 0, canvas.width, canvas.height);
    let painted = 0;
    for (let index = 0; index < data.length; index += 4) {
      if (
        data[index] !== data[0] ||
        data[index + 1] !== data[1] ||
        data[index + 2] !== data[2] ||
        data[index + 3] !== data[3]
      ) {
        painted += 1;
      }
    }
    return painted;
  });
}

test("journey: live spectrum renders sensor traces, legend focus, and order bands", async ({
  page,
}) => {
  await installReadyDashboardRoutes(page);
  await bootLiveDashboard(page, {
    installRoutes: false,
    fakeWebSocket: {
      payload: {
        speed_mps: 25,
        sensors: [
          sensor("001122334455", "Front Left", "front_left_wheel"),
          sensor("001122334466", "Rear Right", "rear_right_wheel"),
        ],
        spectra: {
          sensors: {
            "001122334455": spectrumSeries(12, 0.08, 31),
            "001122334466": spectrumSeries(30, 0.03, 22),
          },
        },
        rotational_speeds: {
          basis_speed_source: "gps",
          wheel: { rpm: 700, mode: "calculated", reason: null },
          driveshaft: { rpm: null, mode: null, reason: "missing_final_drive" },
          engine: { rpm: null, mode: null, reason: "missing_final_drive" },
          order_bands: [
            {
              key: "wheel_1x",
              code: "T1",
              center_hz: 11.7,
              tolerance: 0.08,
              heard_at: ["001122334455"],
            },
          ],
        },
      },
    },
  });

  await expect(page.locator("#spectrumOverlay")).toBeHidden();
  // The orders the live spectra hear, and where; the report still decides.
  const heard = page.locator("#liveOrdersHeard");
  await expect(heard.locator("[data-value]")).toHaveText(
    "T1 at Front Left Wheel",
  );
  await expect(heard).toContainText("the report decides after the drive");
  await expect(page.locator("#specChart canvas")).toBeVisible();
  await expect.poll(() => paintedPixelCount(page)).toBeGreaterThan(500);

  const legend = page.locator("#legend");
  await expect(legend.getByRole("button")).toHaveText([
    "All sensor traces",
    "Front Left Wheel31 dB above floor",
    "Rear Right Wheel22 dB above floor",
  ]);
  const frontLeft = legend.getByRole("button", { name: /Front Left/ });
  await expect(frontLeft).toContainText("31 dB above floor");
  await frontLeft.click();
  await expect(frontLeft).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#spectrumInspector")).toContainText("Front Left");
  await legend.getByRole("button", { name: "All sensor traces" }).click();
  await expect(frontLeft).toHaveAttribute("aria-pressed", "false");

  // The band status names what each family needs.
  const bandStatus = page.locator("#bandStatus");
  await expect(
    bandStatus.locator('[data-band-family="wheel"]'),
  ).toHaveAttribute("data-band-family-state", "on");
  await expect(
    bandStatus.locator('[data-band-family="driveline"]'),
  ).toContainText("needs final drive");
  await expect(bandStatus.locator(".band-status__message")).toHaveCount(0);

  const bandToggle = page.locator("#spectrumBandToggle");
  await expect(bandToggle).toBeVisible();
  await expect(page.locator("#bandLegend")).toBeHidden();
  await bandToggle.click();
  await expect(bandToggle).toHaveAttribute("aria-pressed", "true");
  // Bands lead with the report's order label.
  await expect(page.locator("#bandLegend")).toContainText(
    "T1 · Wheel 1x · heard at Front Left Wheel",
  );
  await expect(page.locator('#bandLegend [data-heard="true"]')).toBeVisible();

  // Hovering the plot inspects the nearest frequency bin.
  const box = await page.locator("#specChart canvas").boundingBox();
  if (box === null) {
    throw new Error("spectrum canvas has no layout box");
  }
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await expect(page.locator("#spectrumInspector")).toContainText("Hz");
});

test("journey: without a car the spectrum still draws and says why there are no bands", async ({
  page,
}) => {
  await bootLiveDashboard(page, {
    fakeWebSocket: {
      payload: {
        speed_mps: 0,
        sensors: [sensor("001122334455", "Front Left", "front_left_wheel")],
        spectra: {
          sensors: { "001122334455": spectrumSeries(12, 0.08, 31) },
        },
      },
    },
  });
  await expect(page.locator(".realtime-logging-shell")).toHaveAttribute(
    "data-layout",
    "setup",
  );
  await expect(page.locator("#specChart canvas")).toBeVisible();
  await expect.poll(() => paintedPixelCount(page)).toBeGreaterThan(500);
  await expect(page.locator("#bandStatus")).toContainText(
    "Order bands need an active car",
  );
});

test("journey: spectrum explains when connected sensors have no frames yet", async ({
  page,
}) => {
  await installReadyDashboardRoutes(page);
  await bootLiveDashboard(page, {
    installRoutes: false,
    fakeWebSocket: {
      payload: {
        sensors: [sensor("001122334455", "Front Left", "front_left_wheel")],
        spectra: { sensors: {} },
      },
    },
  });
  await expect(page.locator("#spectrumOverlay")).toHaveText(
    "Connected, but no spectrum frames yet.",
  );
});

test("journey: demo mode animates sensors and the spectrum without a server", async ({
  page,
}) => {
  const apiRequests: string[] = [];
  await installCommonRoutes(page);
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/")) {
      apiRequests.push(url.pathname);
    }
  });
  await page.goto("/?demo");
  await expect(page.locator("#liveConnectedSensors [data-value]")).toHaveText(
    "5 / 5",
  );
  await expect(page.locator("#spectrumOverlay")).toBeHidden();
  await expect(
    page.locator("#legend").getByRole("button", { name: /Front Left Wheel/ }),
  ).toBeVisible();
  await expect.poll(() => paintedPixelCount(page)).toBeGreaterThan(500);
  // Demo mode never polls recording status.
  expect(apiRequests).not.toContain("/api/recording/status");
});

test("journey: a bad live payload is reported, a good one recovers, and the selected sensor is sent", async ({
  page,
}) => {
  await installReadyDashboardRoutes(page);
  await page.route("**/api/sensors/**", fulfillSensorAction);
  await page.addInitScript(() => {
    const live = window as unknown as {
      emitLive(payload: unknown): void;
      sentLive: unknown[];
    };
    live.sentLive = [];
    // CONNECTING until it opens a task later, like a real socket.
    class ControlledWebSocket {
      static CONNECTING = 0;
      static OPEN = 1;
      static CLOSING = 2;
      static CLOSED = 3;
      readyState = ControlledWebSocket.CONNECTING;
      onopen: ((event: Event) => void) | null = null;
      onmessage: ((event: MessageEvent<string>) => void) | null = null;
      onclose: ((event: CloseEvent) => void) | null = null;
      onerror: ((event: Event) => void) | null = null;
      constructor() {
        setTimeout(() => {
          this.readyState = ControlledWebSocket.OPEN;
          this.onopen?.(new Event("open"));
        }, 0);
        live.emitLive = (payload) =>
          this.onmessage?.(
            new MessageEvent("message", { data: JSON.stringify(payload) }),
          );
      }
      send(data: string) {
        if (this.readyState !== ControlledWebSocket.OPEN) {
          throw new DOMException("Still in CONNECTING state.");
        }
        live.sentLive.push(JSON.parse(data));
      }
      close() {
        this.readyState = ControlledWebSocket.CLOSED;
      }
    }
    window.WebSocket = ControlledWebSocket as unknown as typeof WebSocket;
  });
  await page.goto("/");
  const emit = (payload: unknown) =>
    page.evaluate(
      (body) =>
        (window as unknown as { emitLive(p: unknown): void }).emitLive(body),
      payload,
    );
  const sent = () =>
    page.evaluate(
      () => (window as unknown as { sentLive: unknown[] }).sentLive,
    );
  const valid = (sensors: unknown[]) => ({
    schema_version: EXPECTED_SCHEMA_VERSION,
    server_time: new Date().toISOString(),
    speed_mps: null,
    selected_sensor_id: null,
    rotational_speeds: null,
    sensors,
    spectra: { sensors: {} },
  });
  const sensorA = {
    ...sensor("aa0000000001", "Front Left", "front_left_wheel"),
    frame_samples: 200,
    frame_loss_recent: false,
  };
  const sensorB = {
    ...sensor("bb0000000002", "Rear Right", "rear_right_wheel"),
    frame_samples: 200,
    frame_loss_recent: false,
  };

  await emit({ ...valid([sensorA]), sensors: "not a list" });
  await expect(page.locator("#spectrumOverlay")).toHaveText(
    "Invalid server payload.",
  );
  await expect(page.locator(".wrap")).toHaveAttribute(
    "data-connection-state",
    "degraded",
  );

  // The server's own error frame is its failure, not a malformed payload.
  await emit({ error: "payload_build_failed" });
  await expect(page.locator("#spectrumOverlay")).toHaveText(
    "The server could not prepare live data. It tries again with the next update.",
  );
  await expect(page.getByText("Server error", { exact: true })).toBeVisible();
  await expect(page.locator(".wrap")).toHaveAttribute(
    "data-connection-state",
    "degraded",
  );

  await emit(valid([sensorA, sensorB]));
  await expect(page.locator("#spectrumOverlay")).toHaveText(
    "Connected, but no spectrum frames yet.",
  );
  await expect(page.locator(".wrap")).toHaveAttribute(
    "data-connection-state",
    "live",
  );
  // On connect the (still empty) selection is sent, then the first live sensor.
  await expect
    .poll(sent)
    .toEqual([{ sensor_id: null }, { sensor_id: sensorA.id }]);

  // Removing the selected sensor moves the selection, and the server hears about it.
  await openSensorsTab(page);
  await page.locator('.car-spot[data-code="front_left_wheel"]').click();
  const selection = page.locator("#sensorSelection");
  await selection.locator("summary", { hasText: "More" }).click();
  await selection.getByRole("button", { name: "Remove sensor" }).click();
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: "Confirm" })
    .click();
  await expect
    .poll(sent)
    .toEqual([
      { sensor_id: null },
      { sensor_id: sensorA.id },
      { sensor_id: sensorB.id },
    ]);
});
