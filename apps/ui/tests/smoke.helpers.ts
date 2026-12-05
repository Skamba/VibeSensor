import { test as base, expect, type Page, type Route } from "@playwright/test";
import type {
  AnalysisSettingsPayload,
  AnalysisSettingsRequest,
  BrowserClockPayload,
  CarLibraryBrandsPayload,
  CarLibraryModelsPayload,
  CarsPayload,
  EspFlashHistoryPayload,
  EspFlashLogsPayload,
  EspFlashPortsPayload,
  EspFlashStatusPayload,
  HistoryEntry,
  HistoryInsightsAnalyzingPayload,
  HistoryListPayload,
  LanguagePayload,
  LocationOption,
  RecordingStatusPayload,
  SensorLocationsResponse,
  SpeedSourcePayload,
  SpeedSourceRequest,
  SpeedSourceStatusPayload,
  SpeedUnitPayload,
  UsbInternetStatusPayload,
} from "../src/api/types";
import { defaultAnalysisSettings } from "../src/constants";
import {
  EXPECTED_SCHEMA_VERSION,
  type LiveWsPayload,
  type WsSensorInfo,
} from "../src/contracts/ws_payload_types";
import type { components } from "../src/generated/http_api_contracts";
import {
  createHealthyUpdateStatus,
  createIdleUpdateStatus,
} from "./maintenance_payload_test_support";

function isApiPath(prefix: string): (url: URL) => boolean {
  return (url) =>
    url.pathname === prefix || url.pathname.startsWith(`${prefix}/`);
}

/**
 * Console errors that are not the app's: the browser's log line for each
 * error status a journey stubs on purpose or request it aborts on purpose,
 * and Vite's dev client failing to forward a console message (it forwards
 * when it detects a coding agent, and a journey's fake WebSocket has replaced
 * its HMR socket).
 */
const HARNESS_CONSOLE_ERRORS = [
  /^Failed to load resource: the server responded with a status of \d+/,
  /^Failed to load resource: net::ERR_/,
  /^Failed to send error to Vite server:/,
];

/**
 * Every journey imports `test` from here. An `/api` call that no journey or
 * common route answers gets a 501 and fails the journey that made it, so no
 * request ever falls through to the dev server's backend proxy. An uncaught
 * error, an unhandled rejection or a console error from the app fails the
 * journey too, as in the real-server journey.
 */
export const test = base.extend<{ unstubbedApiGuard: undefined }>({
  unstubbedApiGuard: [
    async ({ page }, use) => {
      const pageErrors: string[] = [];
      page.on("pageerror", (error) => pageErrors.push(error.message));
      page.on("console", (message) => {
        const text = message.text();
        if (
          message.type() === "error" &&
          !HARNESS_CONSOLE_ERRORS.some((pattern) => pattern.test(text))
        ) {
          pageErrors.push(`console.error: ${text}`);
        }
      });
      const unstubbed: string[] = [];
      // Registered first, so every other route is tried before this one.
      await page.route(isApiPath("/api"), async (route) => {
        unstubbed.push(`${route.request().method()} ${requestPath(route)}`);
        await route.fulfill({
          status: 501,
          contentType: "application/json",
          body: JSON.stringify({ detail: "No smoke stub for this API call" }),
        });
      });
      await use(undefined);
      expect(unstubbed, "API calls without a smoke stub").toEqual([]);
      expect(pageErrors, "errors in the page").toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };

/**
 * A live sensor row; `frame_samples` defaults to the canonical 200,
 * `frame_loss_recent` to false and `firmware_status` to "unknown".
 */
export type LiveSensorFixture = Omit<
  WsSensorInfo,
  "frame_samples" | "frame_loss_recent" | "firmware_status"
> &
  Partial<
    Pick<
      WsSensorInfo,
      "frame_samples" | "frame_loss_recent" | "firmware_status"
    >
  >;

/** A connected, unplaced live sensor named by its id; override what differs. */
export function liveSensor(
  id: string,
  overrides: Partial<LiveSensorFixture> = {},
): LiveSensorFixture {
  return {
    id,
    name: id,
    connected: true,
    sample_rate_hz: 1000,
    last_seen_age_ms: 10,
    dropped_frames: 0,
    frames_total: 100,
    location_code: "",
    mac_address: id,
    firmware_version: "fw-1.0.0",
    firmware_status: "unknown",
    ...overrides,
  };
}

/** Live WebSocket fields a journey sets; the rest get neutral defaults. */
export type LivePayloadFixture = Partial<Omit<LiveWsPayload, "sensors">> & {
  sensors?: LiveSensorFixture[];
};

export type FakeWebSocketOptions = {
  payload?: LivePayloadFixture;
};

export type LiveSensorPayloadOptions = {
  sensors?: LiveSensorFixture[];
  speedMps?: number | null;
};

function withCanonicalSensorCadence(
  payload: LivePayloadFixture,
): LivePayloadFixture {
  return payload.sensors
    ? {
        ...payload,
        sensors: payload.sensors.map((sensor) => ({
          frame_samples: 200,
          frame_loss_recent: false,
          firmware_status: "unknown" as const,
          ...sensor,
        })),
      }
    : payload;
}

/** Replaces the WebSocket with one that opens and sends `payload` once. */
export async function installFakeWebSocket(
  page: Page,
  options: FakeWebSocketOptions = {},
): Promise<void> {
  await page.addInitScript(
    ({ payload, schemaVersion }) => {
      const mergedPayload = payload
        ? {
            schema_version: schemaVersion,
            server_time: new Date().toISOString(),
            speed_mps: null,
            sensors: [],
            selected_sensor_id: null,
            rotational_speeds: null,
            ...payload,
          }
        : null;
      // Live-feed sockets opened so far (the dev server's own HMR socket aside).
      const live = window as unknown as { liveSocketCount: number };
      live.liveSocketCount = 0;
      // Like a real socket: CONNECTING until it opens a task later, then
      // OPEN; closing it fires onclose a task later, CLOSED.
      class FakeWebSocket {
        static CONNECTING = 0;
        static OPEN = 1;
        static CLOSING = 2;
        static CLOSED = 3;
        readyState = FakeWebSocket.CONNECTING;
        onopen: ((event: Event) => void) | null = null;
        onmessage: ((event: MessageEvent<string>) => void) | null = null;
        onclose: ((event: CloseEvent) => void) | null = null;
        onerror: ((event: Event) => void) | null = null;
        constructor(url: string) {
          if (new URL(url, location.href).pathname === "/ws") {
            live.liveSocketCount += 1;
          }
          setTimeout(() => {
            if (this.readyState !== FakeWebSocket.CONNECTING) {
              return;
            }
            this.readyState = FakeWebSocket.OPEN;
            this.onopen?.(new Event("open"));
            if (mergedPayload) {
              this.onmessage?.(
                new MessageEvent("message", {
                  data: JSON.stringify(mergedPayload),
                }),
              );
            }
          }, 0);
        }
        send() {
          if (this.readyState !== FakeWebSocket.OPEN) {
            throw new DOMException("Still in CONNECTING state.");
          }
        }
        close() {
          if (this.readyState >= FakeWebSocket.CLOSING) {
            return;
          }
          this.readyState = FakeWebSocket.CLOSING;
          setTimeout(() => {
            this.readyState = FakeWebSocket.CLOSED;
            this.onclose?.(new CloseEvent("close"));
          }, 0);
        }
      }
      window.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
    },
    {
      payload: options.payload
        ? withCanonicalSensorCadence(options.payload)
        : undefined,
      schemaVersion: EXPECTED_SCHEMA_VERSION,
    },
  );
}

async function installLiveSensorPayload(
  page: Page,
  options: LiveSensorPayloadOptions = {},
): Promise<void> {
  const { sensors = [], speedMps = null } = options;
  await installFakeWebSocket(page, {
    payload: {
      server_time: new Date().toISOString(),
      speed_mps: speedMps,
      sensors,
      spectra: { sensors: {} },
    },
  });
}

/**
 * Journey handlers answer what they own and call `route.fallback()` for the
 * rest: the common contract-shaped defaults, then the unstubbed-API guard.
 */
export type CommonRouteOptions = {
  runs?: HistoryEntry[];
  locations?: LocationOption[];
  historyHandler?: (route: Route) => Promise<void>;
  settingsHandler?: (route: Route) => Promise<void>;
  espFlashHandler?: (route: Route) => Promise<void>;
};

export type BootLiveDashboardOptions = CommonRouteOptions & {
  fakeWebSocket?: FakeWebSocketOptions;
  installRoutes?: boolean;
  liveSensorPayload?: LiveSensorPayloadOptions;
};

function jsonOk(body: unknown) {
  return {
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(body),
  };
}

function normalizePathname(pathname: string): string {
  return pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
}

export function requestPath(route: Route): string {
  return normalizePathname(new URL(route.request().url()).pathname);
}

/** Pass the contract type (`fulfillJson<CarsPayload>(...)`) so tsc checks the fixture. */
export async function fulfillJson<T>(route: Route, body: T): Promise<void> {
  await route.fulfill(jsonOk(body));
}

type CaptureReadinessCheck = NonNullable<
  RecordingStatusPayload["capture_readiness"]
>["checks"][number];

type CaptureReadinessCheckInput = {
  state: CaptureReadinessCheck["state"];
  reasonKey: NonNullable<CaptureReadinessCheck["reason_key"]>;
  details?: Record<string, string | number>;
};

type CaptureReadinessInput = {
  isReady: boolean;
  sensors: CaptureReadinessCheckInput;
  reference: CaptureReadinessCheckInput;
  speed: CaptureReadinessCheckInput;
  overall?: CaptureReadinessCheckInput;
};

function readinessCheck(
  checkKey: CaptureReadinessCheck["check_key"],
  input: CaptureReadinessCheckInput,
): CaptureReadinessCheck {
  return {
    check_key: checkKey,
    state: input.state,
    reason_key: input.reasonKey,
    details: input.details ?? {},
  };
}

export function buildCaptureReadiness(
  input: CaptureReadinessInput,
): NonNullable<RecordingStatusPayload["capture_readiness"]> {
  const overall =
    input.overall ??
    (input.isReady
      ? { state: "pass", reasonKey: "capture_ready", details: {} }
      : {
          state: "fail",
          reasonKey: "capture_blocked",
          details: { blocking_check: "reference_ready" },
        });
  return {
    is_ready: input.isReady,
    checks: [
      readinessCheck("sensors_ready", input.sensors),
      readinessCheck("reference_ready", input.reference),
      readinessCheck("speed_stable", input.speed),
      readinessCheck("capture_ready", overall),
    ],
  };
}

/** An idle recording status; blocked on sensors, car and speed unless overridden. */
export function recordingStatus(
  overrides: Partial<RecordingStatusPayload> = {},
): RecordingStatusPayload {
  return {
    enabled: false,
    run_id: null,
    write_error: null,
    analysis_in_progress: false,
    start_time_utc: null,
    samples_written: 0,
    raw_samples_written: 0,
    samples_dropped: 0,
    last_completed_run_id: null,
    last_completed_run_error: null,
    guided_brake_stops: 0,
    no_data_timeout_s: 60,
    capture_readiness: buildCaptureReadiness({
      isReady: false,
      sensors: { state: "fail", reasonKey: "no_live_sensors" },
      reference: { state: "fail", reasonKey: "active_car_missing" },
      speed: { state: "fail", reasonKey: "speed_sample_missing" },
      overall: {
        state: "fail",
        reasonKey: "capture_blocked",
        details: { blocking_check: "sensors_ready" },
      },
    }),
    ...overrides,
  };
}

export const ACTIVE_CAR_SETTINGS: CarsPayload = {
  cars: [{ id: "car-1", name: "Test Hatch", type: "sedan", aspects: {} }],
  active_car_id: "car-1",
};

/** A settings handler with one active car, "Test Hatch"; the rest falls back. */
export async function activeCarSettings(route: Route): Promise<void> {
  if (requestPath(route).startsWith("/api/settings/cars")) {
    await fulfillJson(route, ACTIVE_CAR_SETTINGS);
    return;
  }
  await route.fallback();
}

type Schemas = components["schemas"];

/**
 * Answers a sensor action (identify, set location, remove) as the server does;
 * anything else falls back.
 */
export async function fulfillSensorAction(route: Route): Promise<void> {
  const path = requestPath(route);
  const method = route.request().method();
  const match = /^\/api\/sensors\/([^/]+)(\/identify|\/location)?$/.exec(path);
  const id = match ? decodeURIComponent(match[1]) : "";
  if (match?.[2] === "/identify" && method === "POST") {
    await fulfillJson<Schemas["IdentifyResponse"]>(route, {
      status: "sent",
      cmd_seq: 1,
    });
  } else if (match?.[2] === "/location" && method === "POST") {
    const { location_code } = route.request().postDataJSON() as {
      location_code: string;
    };
    await fulfillJson<Schemas["SetSensorLocationResponse"]>(route, {
      id,
      name: id,
      mac_address: id,
      location_code,
    });
  } else if (match && !match[2] && method === "DELETE") {
    await fulfillJson<Schemas["RemoveSensorResponse"]>(route, {
      id,
      status: "removed",
    });
  } else {
    await route.fallback();
  }
}

/** A GPS receiver with a 3D fix, the server's healthy steady state. */
const GPS_FIX_STATUS: SpeedSourceStatusPayload = {
  connection_state: "connected",
  device: "/dev/ttyACM0",
  effective_speed_kmh: null,
  epv_m: null,
  epx_m: null,
  epy_m: null,
  fallback_active: false,
  fix_dimension: "3d",
  fix_mode: 3,
  fix_wait_s: null,
  gps_enabled: true,
  last_error: null,
  last_update_age_s: 0.4,
  raw_speed_kmh: null,
  reconnect_delay_s: null,
  speed_confidence: "high",
  speed_source: "gps",
  stale_timeout_s: 10,
};

const IDLE_ESP_FLASH_STATUS: EspFlashStatusPayload = {
  auto_detect: true,
  error: null,
  exit_code: null,
  finished_at: null,
  job_id: null,
  last_success_at: null,
  log_count: 0,
  phase: "idle",
  selected_port: null,
  started_at: null,
  state: "idle",
};

/**
 * Settings as a fresh server answers them: no cars, English, km/h, GPS and the
 * backend's analysis defaults. Saved preferences are echoed back and kept.
 */
function settingsDefaults(): (route: Route) => Promise<void> {
  let language: LanguagePayload["language"] = "en";
  let speedUnit: SpeedUnitPayload["speed_unit"] = "kmh";
  let speedSource: SpeedSourcePayload = {
    speed_source: "gps",
    manual_speed_kph: null,
    stale_timeout_s: 10,
  };
  let analysis: AnalysisSettingsPayload = {
    ...defaultAnalysisSettings,
    default_axle_for_speed: "rear",
  };
  return async (route) => {
    const path = requestPath(route);
    const method = route.request().method();
    const body = () => route.request().postDataJSON() as unknown;
    if (
      method === "GET" &&
      (path === "/api/settings/cars" || path === "/api/settings/cars/active")
    ) {
      await fulfillJson<CarsPayload>(route, { cars: [], active_car_id: null });
    } else if (path === "/api/settings/language") {
      if (method === "PUT") {
        language = (body() as LanguagePayload).language;
      }
      await fulfillJson<LanguagePayload>(route, { language });
    } else if (path === "/api/settings/speed-unit") {
      if (method === "PUT") {
        speedUnit = (body() as SpeedUnitPayload).speed_unit;
      }
      await fulfillJson<SpeedUnitPayload>(route, { speed_unit: speedUnit });
    } else if (path === "/api/settings/speed-source") {
      if (method === "PUT") {
        const request = body() as SpeedSourceRequest;
        speedSource = {
          ...speedSource,
          speed_source: request.speed_source ?? speedSource.speed_source,
          manual_speed_kph: request.manual_speed_kph ?? null,
          stale_timeout_s:
            request.stale_timeout_s ?? speedSource.stale_timeout_s,
        };
      }
      await fulfillJson<SpeedSourcePayload>(route, speedSource);
    } else if (
      path === "/api/settings/speed-source/status" &&
      method === "GET"
    ) {
      await fulfillJson<SpeedSourceStatusPayload>(route, GPS_FIX_STATUS);
    } else if (path === "/api/settings/analysis") {
      if (method === "PUT") {
        // The server keeps a stored value for each field the request leaves null.
        const request = Object.entries(body() as AnalysisSettingsRequest);
        analysis = {
          ...analysis,
          ...Object.fromEntries(request.filter(([, value]) => value !== null)),
        };
      }
      await fulfillJson<AnalysisSettingsPayload>(route, analysis);
    } else {
      await route.fallback();
    }
  };
}

async function espFlashDefaults(route: Route): Promise<void> {
  const path = requestPath(route);
  if (route.request().method() !== "GET") {
    await route.fallback();
  } else if (path === "/api/esp-flash/status") {
    await fulfillJson<EspFlashStatusPayload>(route, IDLE_ESP_FLASH_STATUS);
  } else if (path === "/api/esp-flash/ports") {
    await fulfillJson<EspFlashPortsPayload>(route, { ports: [] });
  } else if (path === "/api/esp-flash/history") {
    await fulfillJson<EspFlashHistoryPayload>(route, { attempts: [] });
  } else if (path === "/api/esp-flash/logs") {
    const after = Number(
      new URL(route.request().url()).searchParams.get("after") ?? 0,
    );
    await fulfillJson<EspFlashLogsPayload>(route, {
      from_index: after,
      lines: [],
      next_index: after,
    });
  } else {
    await route.fallback();
  }
}

export async function installCommonRoutes(
  page: Page,
  options: CommonRouteOptions = {},
): Promise<void> {
  await page.route(isApiPath("/api/recording/status"), async (route) => {
    await fulfillJson<RecordingStatusPayload>(route, recordingStatus());
  });
  await page.route(isApiPath("/api/history"), async (route) => {
    const path = requestPath(route);
    if (path === "/api/history" && route.request().method() === "GET") {
      await fulfillJson<HistoryListPayload>(route, {
        runs: options.runs ?? [],
      });
      return;
    }
    const insights = /^\/api\/history\/([^/]+)\/insights$/.exec(path);
    if (insights) {
      // A run without a journey-provided diagnosis is still being analysed.
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          run_id: decodeURIComponent(insights[1]),
          status: "analyzing",
        } satisfies HistoryInsightsAnalyzingPayload),
      });
      return;
    }
    await route.fallback();
  });
  if (options.historyHandler) {
    await page.route(isApiPath("/api/history"), options.historyHandler);
  }
  await page.route(isApiPath("/api/sensor-locations"), async (route) => {
    await fulfillJson<SensorLocationsResponse>(route, {
      locations: options.locations ?? [],
    });
  });
  await page.route(isApiPath("/api/car-library"), async (route) => {
    const path = requestPath(route);
    if (path === "/api/car-library/brands") {
      await fulfillJson<CarLibraryBrandsPayload>(route, { brands: [] });
    } else if (path === "/api/car-library/models") {
      await fulfillJson<CarLibraryModelsPayload>(route, { models: [] });
    } else {
      await route.fallback();
    }
  });
  await page.route(isApiPath("/api/system/browser-clock"), async (route) => {
    await fulfillJson<BrowserClockPayload>(route, {
      action: "within_threshold",
      offset_s: 0,
      time_zone: null,
      runs_corrected: 0,
    });
  });
  await page.route(isApiPath("/api/settings"), settingsDefaults());
  if (options.settingsHandler) {
    await page.route(isApiPath("/api/settings"), options.settingsHandler);
  }
  await page.route(isApiPath("/api/esp-flash"), espFlashDefaults);
  if (options.espFlashHandler) {
    await page.route(isApiPath("/api/esp-flash"), options.espFlashHandler);
  }
  await page.route(isApiPath("/api/update/status"), async (route) => {
    await fulfillJson(route, createIdleUpdateStatus());
  });
  await page.route(isApiPath("/api/health"), async (route) => {
    await fulfillJson(route, createHealthyUpdateStatus());
  });
  await page.route(isApiPath("/api/update/internet-status"), async (route) => {
    await fulfillJson<UsbInternetStatusPayload>(route, {
      detected: false,
      usable: false,
      interface_name: null,
      connection_name: null,
      driver: null,
      ipv4_addresses: [],
      gateway: null,
      has_default_route: false,
      diagnostic: "No USB network interface is currently detected.",
    });
  });
}

export async function bootLiveDashboard(
  page: Page,
  options: BootLiveDashboardOptions = {},
): Promise<void> {
  const {
    fakeWebSocket,
    installRoutes = true,
    liveSensorPayload,
    ...routeOptions
  } = options;
  if (installRoutes) {
    await installCommonRoutes(page, routeOptions);
  }
  if (liveSensorPayload) {
    await installLiveSensorPayload(page, liveSensorPayload);
  } else {
    await installFakeWebSocket(page, fakeWebSocket);
  }
  await page.goto("/");
}

/** Maintenance pages sit under Settings > Advanced, one sub-tab each. */
const ADVANCED_SETTINGS_TABS = ["updateTab", "analysisTab", "espFlashTab"];

async function openSettingsTab(
  page: Page,
  settingsTabId?: string,
): Promise<void> {
  await page.locator("#tab-settings").click();
  if (!settingsTabId) {
    return;
  }
  if (ADVANCED_SETTINGS_TABS.includes(settingsTabId)) {
    await page.locator('[data-settings-tab="advancedTab"]').click();
    await page.locator(`[data-settings-subtab="${settingsTabId}"]`).click();
    return;
  }
  await page.locator(`[data-settings-tab="${settingsTabId}"]`).click();
}

export async function openCarsTab(page: Page): Promise<void> {
  await openSettingsTab(page, "carTab");
}

export async function openAnalysisTab(page: Page): Promise<void> {
  await openSettingsTab(page, "analysisTab");
}

export async function openUpdateTab(page: Page): Promise<void> {
  await openSettingsTab(page, "updateTab");
}

export async function openSensorsTab(page: Page): Promise<void> {
  await openSettingsTab(page, "sensorsTab");
}

export async function openSpeedSourceTab(page: Page): Promise<void> {
  await openSettingsTab(page, "speedSourceTab");
}

export async function openEspFlashTab(page: Page): Promise<void> {
  await openSettingsTab(page, "espFlashTab");
}

export async function openHistoryTab(page: Page): Promise<void> {
  await page.locator("#tab-history").click();
}

/**
 * Changes the speed unit or language in Settings > General, then returns to the
 * view (and settings tab) that was open, as a user would.
 */
export async function selectPreference(
  page: Page,
  select: "#speedUnitSelect" | "#languageSelect",
  value: string,
): Promise<void> {
  const view = await page
    .locator('.menu [role="tab"][aria-selected="true"]')
    .getAttribute("data-view");
  const settingsTab = await page
    .locator('[data-settings-tab][aria-selected="true"]')
    .getAttribute("data-settings-tab");
  await openSettingsTab(page, "generalTab");
  await page.locator(select).selectOption(value);
  if (view !== "settingsView") {
    await page.locator(`.menu [data-view="${view}"]`).click();
  } else if (settingsTab !== "generalTab") {
    await page.locator(`[data-settings-tab="${settingsTab}"]`).click();
  }
}
