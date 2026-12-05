import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type {
  CarRecord,
  RecordingStatusPayload,
  SpeedSourceStatusPayload,
} from "../src/api/types";
import { IDLE_STATUS } from "../src/pages/dashboard/dashboard_model";
import { createDeferred } from "./deferred_test_helpers";
import { json, route, stubFetch } from "./fetch_stub";

type DashboardStore = typeof import("../src/pages/dashboard/dashboard_store");

const server = stubFetch();

const READY: RecordingStatusPayload = {
  ...IDLE_STATUS,
  capture_readiness: {
    is_ready: true,
    capabilities: null,
    checks: [
      { check_key: "sensors_ready", state: "pass" },
      { check_key: "reference_ready", state: "pass" },
      { check_key: "speed_stable", state: "pass" },
      { check_key: "capture_ready", state: "pass" },
    ],
  },
};

const RECORDING: RecordingStatusPayload = {
  ...IDLE_STATUS,
  enabled: true,
  run_id: "run-1",
  elapsed_s: 10,
  guided_phase: null,
  guided_phases_completed: [],
};

const STATUS_POLL_MS = 2_000;

/** The dashboard also polls the speed status; a GPS receiver with a 3D fix. */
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

/**
 * A fresh store per test (it polls and keeps its state at module level),
 * with an active car so Start only waits on the server's readiness.
 */
async function loadStore(): Promise<DashboardStore> {
  vi.resetModules();
  const settings = await import("../src/settings_store");
  settings.applyCars({
    cars: [{ id: "car-1", name: "Test Hatch", aspects: {} } as CarRecord],
    active_car_id: "car-1",
  });
  const store = await import("../src/pages/dashboard/dashboard_store");
  await vi.advanceTimersByTimeAsync(0);
  return store;
}

/** Answers each status load in turn from `answers` (the last one repeats). */
function statusLoads(
  answers: Array<() => Response | Promise<Response>>,
): () => number {
  let loads = 0;
  server.use(
    route("GET /api/recording/status", () => {
      const answer = answers[Math.min(loads, answers.length - 1)];
      loads += 1;
      return answer();
    }),
  );
  return () => loads;
}

describe("dashboard store", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    // The keep-awake video plays on Start; happy-dom has no media playback.
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
    server.use(
      route("POST /api/system/browser-clock", () =>
        json({
          action: "within_threshold",
          offset_s: 0,
          time_zone: null,
          runs_corrected: 0,
        }),
      ),
      route("GET /api/settings/speed-source/status", () =>
        json(GPS_FIX_STATUS),
      ),
    );
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.body.innerHTML = "";
  });

  test("a status poll that fails while Start is on its way keeps Start disabled", async () => {
    let recording = false;
    const loads = statusLoads([
      () => json(READY),
      () => new Response("down", { status: 503 }),
      () => json(recording ? RECORDING : READY),
    ]);
    const start = createDeferred<Response>();
    let starts = 0;
    server.use(
      route("POST /api/recording/start", () => {
        starts += 1;
        return start.promise;
      }),
    );
    const store = await loadStore();
    expect(store.actionBar.value.primary).toMatchObject({
      kind: "start",
      disabled: false,
    });

    void store.startRecording();
    await vi.advanceTimersByTimeAsync(0);
    expect(starts).toBe(1);

    // The Pi is slow to start: one poll fails, the next answers "idle".
    await vi.advanceTimersByTimeAsync(STATUS_POLL_MS);
    await vi.advanceTimersByTimeAsync(STATUS_POLL_MS);
    expect(loads()).toBe(3);
    expect(store.actionBar.value.state).toBe("starting");
    expect(store.actionBar.value.primary).toMatchObject({
      kind: "start",
      disabled: true,
    });

    // A second tap sends nothing: the server would end the run just started.
    void store.startRecording();
    await vi.advanceTimersByTimeAsync(0);
    expect(starts).toBe(1);

    recording = true;
    start.resolve(json(RECORDING));
    await vi.advanceTimersByTimeAsync(0);
    expect(store.actionBar.value.state).toBe("recording");
  });

  test("a refused Start stays explained after the next status polls", async () => {
    statusLoads([() => json(READY)]);
    server.use(
      route("POST /api/recording/start", () =>
        json({ detail: "Cannot start: no active car" }, { status: 409 }),
      ),
    );
    const store = await loadStore();
    await store.startRecording();
    expect(store.recording.value.summaryText).toContain(
      "Cannot start: no active car",
    );

    await vi.advanceTimersByTimeAsync(STATUS_POLL_MS * 3);
    expect(store.recording.value.summaryText).toContain(
      "Cannot start: no active car",
    );
  });

  test("a poll that answers again clears the unavailable status", async () => {
    statusLoads([
      () => json(READY),
      () => new Response("down", { status: 503 }),
      () => json(READY),
    ]);
    const store = await loadStore();
    await vi.advanceTimersByTimeAsync(STATUS_POLL_MS);
    expect(store.recording.value.summaryText).toBe("Unavailable");
    await vi.advanceTimersByTimeAsync(STATUS_POLL_MS);
    expect(store.recording.value.summaryText).not.toBe("Unavailable");
  });

  test("a status poll sent before a guided step was marked never brings the old step back", async () => {
    const olderPoll = createDeferred<Response>();
    const swept = { ...RECORDING, guided_phase: "sweep" as const };
    const loads = statusLoads([
      () => json(RECORDING),
      () => olderPoll.promise,
      () => json(swept),
    ]);
    server.use(route("POST /api/recording/guided-phase", () => json(swept)));
    const store = await loadStore();
    expect(store.guidedTest.value.action?.phase).toBe("sweep");

    // A poll is on its way (the server read the status before the tap)...
    await vi.advanceTimersByTimeAsync(STATUS_POLL_MS);
    expect(loads()).toBe(2);
    await store.advanceGuidedTest("sweep");
    expect(store.guidedTest.value.current?.phase).toBe("sweep");

    // ...and answers after the tap's own response.
    olderPoll.resolve(json(RECORDING));
    await vi.advanceTimersByTimeAsync(0);
    expect(store.guidedTest.value.current?.phase).toBe("sweep");
    expect(store.guidedTest.value.action).toBeNull();
  });
});
