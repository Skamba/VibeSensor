import { describe, expect, test } from "vitest";

import type { CarRecord, RecordingStatusPayload } from "../src/api/types";
import {
  classifyFreshness,
  driveAlerts,
  formatElapsed,
  freshness,
  guidedTestModel,
  IDLE_STATUS,
  isIdle,
  actionBarModel,
  type LiveHealth,
  liveHealth,
  ordersHeard,
  type RecordingInputs,
  recordingModel,
  runsAffected,
  type SetupInputs,
  setupModel,
  speedText,
  stopConfirmation,
  STRONGEST_AVERAGE_MS,
  strongestSensor,
  withLevelFrame,
  withLoggingError,
} from "../src/pages/dashboard/dashboard_model";
import {
  capabilityModel,
  checklist,
  checkDetail,
  type Readiness,
  type ReadinessCheck,
  type ReadinessReason,
} from "../src/pages/dashboard/readiness";
import { setLanguage, t as activeT } from "../src/i18n";
import type {
  AdaptedSensor,
  RotationalSpeeds,
} from "../src/transport/live_models";

const t = (key: string, vars?: Record<string, unknown>) =>
  vars && Object.keys(vars).length ? `${key}:${JSON.stringify(vars)}` : key;
const formatInt = (value: number) => String(value);

function sensor(overrides: Partial<AdaptedSensor> = {}): AdaptedSensor {
  return {
    id: "a",
    name: "Front Left",
    connected: true,
    mac_address: "a",
    location_code: "front_left_wheel",
    last_seen_age_ms: 10,
    dropped_frames: 0,
    frame_loss_recent: false,
    frames_total: 1,
    frame_samples: 200,
    sample_rate_hz: 400,
    firmware_version: null,
    firmware_status: "unknown",
    ...overrides,
  } as AdaptedSensor;
}

function status(
  overrides: Partial<RecordingStatusPayload> = {},
): RecordingStatusPayload {
  return { ...IDLE_STATUS, ...overrides };
}

function readiness(
  isReady: boolean,
  checks: Array<
    [
      ReadinessCheck["check_key"],
      ReadinessCheck["state"],
      ReadinessReason,
      Record<string, number>?,
    ]
  >,
): Readiness {
  return {
    is_ready: isReady,
    checks: checks.map(([check_key, state, reason_key, details]) => ({
      check_key,
      state,
      reason_key,
      details: details ?? {},
    })),
  };
}

const NOT_READY = readiness(false, [
  ["sensors_ready", "pass", "sensors_ready", { live_sensor_count: 4 }],
  ["reference_ready", "fail", "speed_source_missing"],
  ["speed_stable", "warn", "speed_sample_missing"],
  ["capture_ready", "fail", "capture_blocked"],
]);

const OK_HEALTH: LiveHealth = { variant: "ok", text: "ok", summary: "" };

function recording(overrides: Partial<RecordingInputs> = {}) {
  return recordingModel(
    {
      status: status(),
      pending: null,
      carBlock: null,
      setupIncomplete: false,
      health: OK_HEALTH,
      speedUnit: "kmh",
      gpsReceiverMissing: false,
      gpsFixWaitS: null,
      connectedText: "1",
      assignedText: "1",
      elapsedText: "0:30",
      lastRunElapsedText: "1:05",
      ...overrides,
    },
    t,
    formatInt,
  );
}

describe("recording card", () => {
  test("without an active car Start is blocked and the setup card leads instead", () => {
    const model = recording({
      carBlock: "no_cars",
      setupIncomplete: true,
      status: status({ capture_readiness: NOT_READY }),
    });
    expect(model).toMatchObject({
      setupMode: true,
      phaseText: "dashboard.recording_phase.blocked",
      summaryPanel: null,
      startDisabled: true,
    });
  });

  test("while setup is incomplete the card leaves the next step to the setup checklist", () => {
    const model = recording({
      setupIncomplete: true,
      status: status({ capture_readiness: NOT_READY }),
    });
    expect(model.summaryPanel).toBeNull();
    expect(model.checklist).toBeNull();
    expect(model.startDisabled).toBe(true);
  });

  test("failing readiness shows the first failing check with its fix and a checklist of open items", () => {
    const model = recording({
      status: status({ capture_readiness: NOT_READY }),
    });
    expect(model.setupMode).toBe(true);
    expect(model.phaseText).toBe("dashboard.recording_phase.preparing");
    expect(model.summaryPanel).toEqual({
      title: "dashboard.logging.blocked.setup.title",
      body: "dashboard.capture_readiness.reference_ready.speed_source_missing",
      detail: null,
      action: {
        action: "open-speed-source",
        label: "dashboard.logging.blocked.setup.action.speed_source",
        variant: "primary",
      },
    });
    expect(
      model.checklist?.map((item) => [item.checkKey, item.stateText]),
    ).toEqual([
      ["reference_ready", "dashboard.capture_readiness.state.fail"],
      ["speed_stable", "dashboard.capture_readiness.state.advice"],
    ]);
    expect(model.startDisabled).toBe(true);
  });

  test("a missing live speed with GPS but no receiver names the receiver", () => {
    const detail = (gpsReceiverMissing: boolean) =>
      recording({
        status: status({ capture_readiness: NOT_READY }),
        gpsReceiverMissing,
      }).summaryPanel?.detail;
    expect(detail(true)).toBe(
      "speed.gps_no_receiver.title: speed.gps_no_receiver.body",
    );
    expect(detail(false)).toBeNull();
  });

  test("a receiver still waiting for a fix says how long and where to put it", () => {
    const model = recording({
      status: status({ capture_readiness: NOT_READY }),
      gpsFixWaitS: 47.6,
    });
    expect(model.summaryPanel?.detail).toBe(
      'speed.gps_waiting_fix:{"seconds":"47"}',
    );
  });

  test("after a finished run a greyed-out Start still says why", () => {
    const saved = recording({
      status: status({
        last_completed_run_id: "run-1",
        capture_readiness: NOT_READY,
      }),
      gpsFixWaitS: 12,
    });
    expect(saved.summaryPanel?.title).toBe("dashboard.logging.saved.title");
    expect(saved.startDisabled).toBe(true);
    expect(saved.blockedReason).toBe(
      `dashboard.logging.start_blocked:${JSON.stringify({
        reason:
          "dashboard.capture_readiness.reference_ready.speed_source_missing " +
          'speed.gps_waiting_fix:{"seconds":"12"}',
      })}`,
    );
    const ready = recording({
      status: status({
        last_completed_run_id: "run-1",
        capture_readiness: readiness(true, [
          ["sensors_ready", "pass", "sensors_ready"],
        ]),
      }),
    });
    expect(ready.blockedReason).toBeNull();
    expect(ready.startDisabled).toBe(false);
  });

  test("a parked car can start: unsteady speed is only advice", () => {
    const parked = readiness(true, [
      ["sensors_ready", "pass", "sensors_ready", { live_sensor_count: 4 }],
      ["reference_ready", "pass", "reference_ready"],
      ["speed_stable", "warn", "speed_too_low", { minimum_speed_kmh: 30 }],
      ["capture_ready", "pass", "ready_with_warnings"],
    ]);
    const model = recording({ status: status({ capture_readiness: parked }) });
    expect(model.startDisabled).toBe(false);
    expect(model.setupMode).toBe(false);
  });

  test("a missing active car points at the car settings", () => {
    const model = recording({
      status: status({
        capture_readiness: readiness(false, [
          ["sensors_ready", "pass", "sensors_ready"],
          ["reference_ready", "fail", "active_car_missing"],
        ]),
      }),
    });
    expect(model.summaryPanel?.action?.action).toBe("open-cars");
  });

  test("ready to record enables Start and lists every check", () => {
    const ready = readiness(true, [
      [
        "sensors_ready",
        "warn",
        "limited_sensor_coverage",
        { live_sensor_count: 1 },
      ],
      ["reference_ready", "pass", "reference_ready"],
      ["speed_stable", "pass", "speed_stable"],
      ["capture_ready", "pass", "ready_with_warnings"],
    ]);
    const model = recording({ status: status({ capture_readiness: ready }) });
    expect(model.startDisabled).toBe(false);
    expect(model.setupMode).toBe(false);
    expect(model.summaryText).toBe(
      'dashboard.capture_readiness.sensors_ready.limited_sensor_coverage:{"count":1}',
    );
    expect(model.checklist).toHaveLength(3);
  });

  test("recording shows elapsed time, the run id and an enabled Stop", () => {
    const model = recording({
      // Live counts the raw samples stored, as History does, not the analysis rows.
      status: status({
        enabled: true,
        run_id: "run-1",
        samples_written: 24,
        raw_samples_written: 9600,
      }),
    });
    expect(model).toMatchObject({
      phaseText: "dashboard.recording_phase.recording",
      elapsedText: "0:30",
      samplesText: "9600",
      runIdText: 'dashboard.logging.run_id:{"runId":"run-1"}',
      showStop: true,
      stopDisabled: false,
      showPill: false,
    });
  });

  test("a write error during recording shows in the pill", () => {
    const model = recording({
      status: status({ enabled: true, write_error: "disk full" }),
    });
    expect(model).toMatchObject({
      pillVariant: "bad",
      pillText: "disk full",
      showPill: true,
    });
  });

  test("processing and saved runs keep the finished run's elapsed time and link to History", () => {
    const processing = recording({
      status: status({
        analysis_in_progress: true,
        last_completed_run_id: "run-1",
      }),
    });
    expect(processing.phaseText).toBe("dashboard.recording_phase.processing");
    expect(processing.elapsedText).toBe("1:05");
    expect(processing.summaryPanel?.action?.action).toBe("open-history");
    const saved = recording({
      status: status({ last_completed_run_id: "run-1" }),
    });
    expect(saved.phaseText).toBe("dashboard.recording_phase.saved");
    expect(saved.elapsedText).toBe("1:05");
  });

  test("the first run after a server restart keeps its name and samples while analysed", () => {
    // The stop response clears run_id and nothing has completed yet.
    const stopped = recording({
      status: status({
        analysis_in_progress: true,
        last_run_id: "run-7",
        raw_samples_written: 4800,
      }),
    });
    expect(stopped.summaryPanel?.title).toBe(
      "dashboard.logging.processing.title",
    );
    expect(stopped.runIdText).toBe(
      'dashboard.logging.last_run_id:{"runId":"run-7"}',
    );
    expect(stopped.samplesText).toBe("4800");
    // An analysis the server resumed after a restart: no counts describe that run.
    const resumed = recording({
      status: status({ analysis_in_progress: true, raw_samples_written: 0 }),
    });
    expect(resumed.samplesText).toBe("--");
    expect(resumed.runIdText).toBe("");
    expect(JSON.stringify(resumed)).not.toContain("status.unavailable");
  });

  test("a run that stopped by itself says why, until the next run starts", () => {
    const notice = (overrides: Partial<RecordingStatusPayload>) =>
      driveAlerts({ status: status(overrides), keepAwake: "off" }, t, formatInt)
        .stopNotice;
    expect(notice({ last_stop_reason: "max_duration" })).toEqual({
      body: "dashboard.logging.auto_stopped_max_duration",
      tone: "info",
    });
    expect(notice({ last_stop_reason: "no_data_timeout" })).toEqual({
      title: "dashboard.logging.auto_stopped_no_data.title",
      body: 'dashboard.logging.auto_stopped_no_data.body:{"seconds":"60"}',
      tone: "error",
    });
    expect(notice({ last_stop_reason: "manual" })).toBeNull();
    expect(
      notice({ enabled: true, run_id: "run-2", last_stop_reason: null }),
    ).toBeNull();
    // The saved-run panel keeps its own detail.
    expect(
      recording({
        status: status({
          last_completed_run_id: "run-1",
          last_stop_reason: "max_duration",
        }),
      }).summaryPanel?.detail,
    ).toBe("dashboard.logging.saved.detail");
  });

  test("a quiet sensor while recording warns with the time left before the stop", () => {
    const alerts = (noDataS: number | null) =>
      driveAlerts(
        {
          status: status({
            enabled: true,
            run_id: "run-1",
            no_data_s: noDataS,
            no_data_timeout_s: 60,
          }),
          keepAwake: "video",
        },
        t,
        formatInt,
      );
    expect(alerts(null).sensorSilent).toBeNull();
    expect(alerts(4.9).sensorSilent).toBeNull();
    expect(alerts(12.4).sensorSilent).toEqual({
      title: "dashboard.logging.sensor_silent.title",
      body: 'dashboard.logging.sensor_silent.body:{"seconds":"12","remaining":"48"}',
      tone: "error",
    });
    expect(alerts(75).sensorSilent?.body).toContain('"remaining":"0"');
  });

  test("while recording, the auto-lock hint shows unless a wake lock holds the screen", () => {
    const hint = (keepAwake: "wake-lock" | "video" | "off", enabled = true) =>
      driveAlerts(
        { status: status({ enabled, run_id: "run-1" }), keepAwake },
        t,
        formatInt,
      ).keepAwakeHint;
    const shown = {
      body: "dashboard.logging.keep_awake_hint",
      detail: "dashboard.logging.keep_awake_detail",
    };
    expect(hint("video")).toEqual(shown);
    expect(hint("off")).toEqual(shown);
    expect(hint("wake-lock")).toBeNull();
    expect(hint("video", false)).toBeNull();
  });

  test("pending start and stop disable both buttons", () => {
    expect(recording({ pending: "starting" })).toMatchObject({
      phaseText: "dashboard.recording_phase.starting",
      startDisabled: true,
      showStop: false,
    });
    expect(
      recording({ pending: "stopping", status: status({ enabled: true }) }),
    ).toMatchObject({
      phaseText: "dashboard.recording_phase.stopping",
      showStop: true,
      stopDisabled: true,
    });
  });

  test("errors replace the summary; an unreadable status blanks the card", () => {
    const base = recording({
      status: status({ last_completed_run_id: "run-1" }),
    });
    expect(
      withLoggingError(base, { kind: "error", message: "boom" }, t),
    ).toMatchObject({
      pillText: "boom",
      summaryText: "boom",
      summaryPanel: null,
      phaseText: "dashboard.recording_phase.saved",
    });
    expect(
      withLoggingError(base, { kind: "unavailable", message: "" }, t),
    ).toMatchObject({
      phaseText: "status.unavailable",
      samplesText: "--",
      startDisabled: true,
      showStop: false,
    });
  });
});

describe("first-run setup", () => {
  const ACTIVE = {
    kind: "active",
    car: { name: "Test Sedan" } as CarRecord,
  } as const;
  const setup = (overrides: Partial<SetupInputs> = {}) =>
    setupModel(
      {
        carSelection: ACTIVE,
        readiness: readiness(true, [
          ["sensors_ready", "pass", "sensors_ready"],
          ["reference_ready", "pass", "reference_ready"],
        ]),
        connected: 4,
        speedDoneText: "GPS gives a live speed.",
        speedHint: null,
        speedUnit: "kmh",
        ...overrides,
      },
      t,
      formatInt,
    );
  const states = (model: ReturnType<typeof setup>) =>
    model?.steps.map((step) => `${step.key}:${step.state}`);

  test("waits for the car list and the first readiness report", () => {
    expect(setup({ carSelection: { kind: "loading" } })).toBeNull();
    expect(setup({ readiness: null })).toBeNull();
  });

  test("a blank box starts at the car; speed waits for it and sensors are open", () => {
    const model = setup({
      carSelection: { kind: "no_cars" },
      connected: 0,
      readiness: readiness(false, [
        ["sensors_ready", "fail", "no_live_sensors"],
        ["reference_ready", "fail", "active_car_missing"],
      ]),
    });
    expect(states(model)).toEqual([
      "car:current",
      "speed:todo",
      "sensors:todo",
    ]);
    expect(model?.next?.key).toBe("car");
    expect(model?.steps[0]).toMatchObject({
      status: "dashboard.setup.car.no_cars",
      action: {
        action: "open-add-car",
        label: "dashboard.setup.action.add_car",
      },
    });
    expect(model?.steps[1]?.status).toBe("dashboard.setup.speed.after_car");
    expect(model?.steps[2]?.action?.label).toBe(
      "dashboard.setup.action.sensors",
    );
  });

  test("saved cars without an active one point at the car list", () => {
    const model = setup({ carSelection: { kind: "no_active_car" } });
    expect(model?.steps[0]?.action?.action).toBe("open-cars");
  });

  test("a missing speed names the reason and the receiver hint", () => {
    const model = setup({
      readiness: readiness(false, [
        ["sensors_ready", "pass", "sensors_ready"],
        ["reference_ready", "fail", "speed_sample_missing"],
      ]),
      speedHint: "Plug in the receiver.",
    });
    expect(states(model)).toEqual([
      "car:done",
      "speed:current",
      "sensors:done",
    ]);
    expect(model?.steps[0]).toMatchObject({
      status: "Test Sedan",
      action: null,
    });
    expect(model?.next).toMatchObject({
      key: "speed",
      status:
        "dashboard.capture_readiness.reference_ready.speed_sample_missing Plug in the receiver.",
      action: { action: "open-speed-source" },
    });
  });

  test("unplaced sensors are counted on the button", () => {
    const model = setup({
      readiness: readiness(false, [
        [
          "sensors_ready",
          "fail",
          "sensor_locations_missing",
          { unassigned_sensor_count: 3 },
        ],
        ["reference_ready", "pass", "reference_ready"],
      ]),
    });
    expect(model?.next).toMatchObject({
      key: "sensors",
      action: {
        action: "open-sensors",
        label: 'dashboard.setup.action.place_sensors:{"count":3}',
      },
    });
  });

  test("other readiness problems do not reopen setup", () => {
    const model = setup({
      readiness: readiness(false, [
        ["sensors_ready", "fail", "frame_loss_high"],
        ["reference_ready", "pass", "reference_ready"],
        ["speed_stable", "warn", "speed_variation_high"],
      ]),
    });
    expect(model?.next).toBeNull();
    expect(model?.steps[2]?.status).toBe(
      'dashboard.setup.sensors.done:{"count":4}',
    );
  });
});

describe("action bar", () => {
  const READY = readiness(true, [
    ["sensors_ready", "pass", "sensors_ready"],
    ["reference_ready", "pass", "reference_ready"],
    ["capture_ready", "pass", "capture_ready"],
  ]);
  const bar = (
    input: {
      status?: Partial<RecordingStatusPayload>;
      pending?: "starting" | "stopping" | null;
      setup?: ReturnType<typeof setupModel>;
      error?: { kind: "error" | "unavailable"; message: string } | null;
    } = {},
  ) => {
    const st = status(input.status ?? { capture_readiness: READY });
    const pending = input.pending ?? null;
    const base = recording({
      status: st,
      pending,
      setupIncomplete: Boolean(input.setup),
    });
    return actionBarModel(
      {
        status: st,
        pending,
        recording: input.error ? withLoggingError(base, input.error, t) : base,
        setup: input.setup ?? null,
        error: input.error ?? null,
      },
      t,
    );
  };

  test("ready offers an enabled Start", () => {
    expect(bar()).toMatchObject({
      state: "ready",
      title: "dashboard.bar.ready",
      primary: { kind: "start", disabled: false },
      secondary: null,
    });
  });

  test("an unfinished setup offers its next step", () => {
    const setup = setupModel(
      {
        carSelection: { kind: "no_cars" },
        readiness: NOT_READY,
        connected: 0,
        speedDoneText: "",
        speedHint: null,
        speedUnit: "kmh",
      },
      t,
      formatInt,
    );
    expect(
      bar({ status: { capture_readiness: NOT_READY }, setup }),
    ).toMatchObject({
      state: "setup",
      title:
        'dashboard.bar.setup_step:{"n":1,"total":3,"step":"dashboard.setup.car.title"}',
      primary: { kind: "setup", action: "open-add-car" },
    });
  });

  test("before the first readiness report Start waits", () => {
    expect(bar({ status: {} })).toMatchObject({
      state: "checking",
      primary: { kind: "start", disabled: true },
    });
  });

  test("a blocked Start says why", () => {
    expect(bar({ status: { capture_readiness: NOT_READY } })).toMatchObject({
      state: "blocked",
      detail:
        "dashboard.capture_readiness.reference_ready.speed_source_missing",
      error: false,
      primary: { kind: "start", disabled: true },
    });
  });

  test("recording turns the bar into Stop with the elapsed time", () => {
    expect(bar({ status: { enabled: true, run_id: "r" } })).toMatchObject({
      state: "recording",
      elapsed: "0:30",
      primary: { kind: "stop", disabled: false },
    });
    expect(
      bar({ status: { enabled: true, run_id: "r" }, pending: "stopping" }),
    ).toMatchObject({
      state: "stopping",
      primary: { kind: "stop", disabled: true },
    });
    expect(
      bar({ status: { enabled: true, write_error: "disk full" } }),
    ).toMatchObject({
      detail: "disk full",
      error: true,
    });
  });

  test("after Stop it opens History and still offers a new run", () => {
    expect(
      bar({
        status: { analysis_in_progress: true, capture_readiness: READY },
      }),
    ).toMatchObject({
      state: "after",
      title: "dashboard.bar.analyzing",
      primary: { kind: "history" },
      secondary: { kind: "start", disabled: false },
    });
    expect(
      bar({ status: { last_completed_run_id: "r", capture_readiness: READY } })
        .title,
    ).toBe("dashboard.bar.saved");
  });

  test("starting, a failed request and a lost status", () => {
    expect(bar({ pending: "starting" }).state).toBe("starting");
    expect(bar({ error: { kind: "error", message: "boom" } })).toMatchObject({
      detail: "boom",
      error: true,
    });
    expect(bar({ error: { kind: "unavailable", message: "" } })).toMatchObject({
      state: "unavailable",
      primary: { kind: "start", disabled: true },
    });
  });
});

describe("run health", () => {
  const locationOf = (c: AdaptedSensor) => c.location_code ?? "";
  const health = (
    sensors: AdaptedSensor[],
    overrides: Partial<RecordingStatusPayload> = {},
    carActive = true,
  ) =>
    liveHealth(
      {
        sensors,
        locationOf,
        status: status(overrides),
        carActive,
        speedUnit: "kmh",
      },
      t,
      formatInt,
    );

  test("reports the most important problem first", () => {
    expect(health([sensor()], { write_error: "disk" }).variant).toBe("bad");
    expect(health([]).text).toBe("dashboard.health.no_signal");
    expect(health([sensor()], {}, false).summary).toBe(
      "dashboard.logging.active_car_required",
    );
    expect(health([sensor({ frame_loss_recent: true })]).summary).toBe(
      'dashboard.logging.frame_loss:{"count":1}',
    );
    // Old loss (the never-resetting total) alone no longer needs attention.
    expect(health([sensor({ dropped_frames: 2 })]).summary).not.toContain(
      "frame_loss",
    );
    expect(health([sensor({ location_code: "" })]).summary).toBe(
      'dashboard.logging.unassigned:{"count":1}',
    );
    expect(
      health([sensor(), sensor({ id: "b", connected: false })]).summary,
    ).toBe('dashboard.logging.offline:{"count":1}');
  });

  test("is ok while recording or ready", () => {
    expect(health([sensor()], { enabled: true })).toMatchObject({
      variant: "ok",
      text: "dashboard.health.recording",
    });
    expect(health([sensor()])).toMatchObject({
      variant: "ok",
      text: "dashboard.health.ready",
    });
    expect(health([sensor()], { capture_readiness: NOT_READY }).summary).toBe(
      "dashboard.capture_readiness.reference_ready.speed_source_missing",
    );
  });
});

describe("live overview helpers", () => {
  test("orders heard name each heard order's sensors, and the report still decides", () => {
    const speeds = (order_bands: RotationalSpeeds["order_bands"]) => ({
      basis_speed_source: null,
      wheel: { rpm: 600, mode: null, reason: null },
      driveshaft: { rpm: null, mode: null, reason: null },
      engine: { rpm: null, mode: null, reason: null },
      order_bands,
    });
    const names: Record<string, string> = { a: "Front Left", b: "Engine Bay" };
    const name = (id: string) => names[id] ?? null;
    const detail = "dashboard.orders_heard_detail";
    expect(
      ordersHeard(
        speeds([
          {
            key: "wheel_1x",
            code: "T1",
            center_hz: 12,
            tolerance: 0.1,
            heard_at: ["a"],
          },
          { key: "wheel_2x", code: "T2", center_hz: 24, tolerance: 0.1 },
          {
            key: "engine_2x",
            code: "E2",
            center_hz: 60,
            tolerance: 0.1,
            heard_at: ["b", "a"],
          },
        ]),
        name,
        t,
      ),
    ).toEqual({
      value: [
        t("dashboard.order_heard_at", { code: "T1", sensors: "Front Left" }),
        t("dashboard.order_heard_at", {
          code: "E2",
          sensors: "Engine Bay, Front Left",
        }),
      ].join(" · "),
      detail,
    });
    expect(
      ordersHeard(
        speeds([
          { key: "wheel_1x", code: "T1", center_hz: 12, tolerance: 0.1 },
        ]),
        name,
        t,
      ),
    ).toEqual({ value: "dashboard.orders_heard_none", detail });
    expect(ordersHeard(speeds(null), name, t)).toEqual({
      value: "dashboard.orders_heard_waiting",
      detail,
    });
  });

  test("freshness is relative to the slowest sensor's frame cadence", () => {
    const sensors = [{ sample_rate_hz: 400, frame_samples: 200 }];
    expect(classifyFreshness(503, sensors)).toBe("fresh");
    expect(classifyFreshness(625, sensors)).toBe("fresh");
    expect(classifyFreshness(900, sensors)).toBe("delayed");
    expect(classifyFreshness(1300, sensors)).toBe("stale");
  });

  test("freshness says when only sensors stream without a speed reference", () => {
    expect(freshness([], null, t, formatInt)).toEqual({
      value: "dashboard.data_freshness_none",
      detail: null,
    });
    expect(freshness([sensor()], NOT_READY, t, formatInt)).toEqual({
      value: "dashboard.data_freshness_sensors_only",
      detail: "dashboard.data_freshness_sensors_only_detail",
    });
    // The state word is the value; its age goes on the smaller line under it.
    expect(
      freshness([sensor({ last_seen_age_ms: 20 })], null, t, formatInt),
    ).toEqual({
      value: "dashboard.data_freshness_fresh",
      detail: 'status.age_ms_ago:{"value":"20"}',
    });
  });

  test("the strongest sensor is the connected one with the most mg, averaged over a few seconds", () => {
    const frame = (levels: Record<string, [number, number]>) =>
      ({
        sensors: Object.fromEntries(
          Object.entries(levels).map(([id, [mg, db]]) => [
            id,
            { peak_mg: mg, strength_metrics: { vibration_strength_db: db } },
          ]),
        ),
      }) as never;
    const sensors = [
      sensor(),
      sensor({ id: "b" }),
      sensor({ id: "c", connected: false }),
    ];
    // Ranked by mg, as the report ranks locations, not by dB above each
    // sensor's own floor; a disconnected sensor never counts.
    let history = withLevelFrame(
      [],
      frame({ a: [400, 30], b: [100, 34], c: [900, 40] }),
      0,
    );
    expect(strongestSensor(sensors, history)).toEqual({
      sensor: sensors[0],
      tied: 1,
      mg: 400,
      db: 30,
    });
    // One frame where b peaks does not move it: the level is averaged in
    // power over the last few seconds.
    history = withLevelFrame(
      history,
      frame({ a: [400, 32], b: [450, 35] }),
      1_000,
    );
    const averaged = strongestSensor(sensors, history);
    expect(averaged?.sensor?.id).toBe("a");
    expect(averaged?.mg).toBeCloseTo(400);
    expect(averaged?.db).toBeCloseTo(31);
    // Frames older than the average drop out.
    history = withLevelFrame(
      history,
      frame({ a: [300, 30], b: [450, 35] }),
      STRONGEST_AVERAGE_MS + 500,
    );
    expect(history.map((entry) => entry.atMs)).toEqual([
      1_000,
      STRONGEST_AVERAGE_MS + 500,
    ]);
    expect(strongestSensor([sensor()], [])).toBeNull();
  });

  test("no sensor stands out while another is within the report's tie ratio", () => {
    const history = withLevelFrame(
      [],
      {
        sensors: {
          a: { peak_mg: 110, strength_metrics: { vibration_strength_db: 30 } },
          b: { peak_mg: 100, strength_metrics: { vibration_strength_db: 29 } },
          c: { peak_mg: 50, strength_metrics: { vibration_strength_db: 25 } },
        },
      } as never,
      0,
    );
    const sensors = [sensor(), sensor({ id: "b" }), sensor({ id: "c" })];
    // The road rings every wheel alike: 110 mg is under 1.15x 100 mg.
    expect(strongestSensor(sensors, history)).toEqual({
      sensor: null,
      tied: 2,
      mg: 110,
      db: 30,
    });
    // Past the ratio one sensor stands out.
    expect(
      strongestSensor([sensor(), sensor({ id: "c" })], history)?.sensor?.id,
    ).toBe("a");
  });

  test("elapsed time counts on from the server's monotonic elapsed time", () => {
    const receivedAt = 1_000_000;
    const at = (seconds: number) => receivedAt + seconds * 1000;
    expect(formatElapsed(60, receivedAt, at(5))).toBe("1:05");
    expect(formatElapsed(3720, receivedAt, at(5.9))).toBe("1:02:05");
    // A browser clock that steps back never counts down.
    expect(formatElapsed(10, receivedAt, at(-30))).toBe("0:10");
    expect(formatElapsed(null, receivedAt, at(1))).toBe("--");
  });

  test("speed shows in the chosen unit, or a placeholder without a reading", () => {
    const fmt = (value: number, digits: number) => value.toFixed(digits);
    // The number is the value; its source goes on the smaller line under it.
    expect(speedText(10, "kmh", "speed.gps", t, fmt)).toEqual({
      value: 'speed.value:{"unit":"speed.unit.kmh","value":"36.0"}',
      detail: "speed.gps",
    });
    expect(
      speedText(10, "kmh", "speed.fallback", t, fmt, "No GPS receiver found"),
    ).toEqual({
      value: 'speed.value:{"unit":"speed.unit.kmh","value":"36.0"}',
      detail: 'speed.fallback:{"reason":"No GPS receiver found"}',
    });
    expect(speedText(10, "mps", "speed.gps", t, fmt).value).toBe(
      'speed.value:{"unit":"speed.unit.mps","value":"10.0"}',
    );
    expect(speedText(null, "kmh", "speed.gps", t, fmt)).toEqual({
      value: 'speed.none:{"unit":"speed.unit.kmh"}',
      detail: null,
    });
  });

  test("History reloads only when a run starts, stops, or finishes", () => {
    expect(runsAffected(status(), status({ samples_written: 9 }))).toBe(false);
    expect(runsAffected(status(), status({ enabled: true }))).toBe(true);
    expect(runsAffected(status(), status({ last_completed_run_id: "r" }))).toBe(
      true,
    );
    expect(isIdle(status({ last_completed_run_id: "r" }))).toBe(false);
  });
});

describe("readiness text", () => {
  test("fills in counts and unknown reasons read as ready", () => {
    const [stabilizing, unknown, other] = readiness(false, [
      ["speed_stable", "fail", "speed_stabilizing", { dwell_remaining_s: 2.2 }],
      [
        "sensors_ready",
        "fail",
        "something_new" as ReadinessReason,
        { live_sensor_count: 3 },
      ],
      ["new_check" as ReadinessCheck["check_key"], "fail", "capture_blocked"],
    ]).checks;
    expect(checkDetail(stabilizing, t, formatInt, "kmh")).toBe(
      'dashboard.capture_readiness.speed_stable.speed_stabilizing:{"seconds":"3"}',
    );
    expect(checkDetail(unknown, t, formatInt, "kmh")).toBe(
      'dashboard.capture_readiness.sensors_ready.ready:{"count":3}',
    );
    expect(checkDetail(other, t, formatInt, "kmh")).toBe(
      "dashboard.capture_readiness.capture_ready.capture_blocked",
    );
  });

  test("frame loss names the lost share: a block above 2 %, a warning below", async () => {
    // The real catalog: a key-echoing `t` would pass with no message at all.
    const [high, low] = readiness(false, [
      ["sensors_ready", "fail", "frame_loss_high", { frame_loss_pct: 4.2 }],
      ["sensors_ready", "warn", "recent_frame_loss", { frame_loss_pct: 1 }],
    ]).checks;
    expect(checkDetail(high, activeT, formatInt, "kmh")).toBe(
      "The live sensors lost 4.2% of their frames in the last 10 s; move them or the Pi closer together, or wait until the Wi-Fi settles.",
    );
    expect(checkDetail(low, activeT, formatInt, "kmh")).toBe(
      "The live sensors lost 1.0% of their frames in the last 10 s; recording works, but the run may have a gap.",
    );
    await setLanguage("nl");
    try {
      expect(checkDetail(high, activeT, formatInt, "kmh")).toBe(
        "De live sensoren verloren 4,2% van hun frames in de afgelopen 10 s; zet ze of de Pi dichter bij elkaar, of wacht tot de Wi-Fi stabiel is.",
      );
    } finally {
      await setLanguage("en");
    }
  });

  test("every reason the server sends reads as a message in both languages", async () => {
    // Typed as complete records: a new check or reason in the contract fails
    // tsc here until it is listed, and so gets checked against the catalogs.
    const checkKeys: Record<ReadinessCheck["check_key"], true> = {
      sensors_ready: true,
      reference_ready: true,
      speed_stable: true,
      capture_ready: true,
    };
    const reasons: Record<ReadinessReason, true> = {
      sensors_ready: true,
      no_live_sensors: true,
      sensor_locations_missing: true,
      frame_loss_high: true,
      sensor_timing_unreliable: true,
      recent_frame_loss: true,
      limited_sensor_coverage: true,
      reference_ready: true,
      active_car_missing: true,
      speed_source_missing: true,
      speed_source_not_live: true,
      speed_source_fallback_active: true,
      speed_sample_missing: true,
      speed_sample_stale: true,
      obd_rpm_missing: true,
      obd_rpm_stale: true,
      speed_stable: true,
      speed_too_low: true,
      speed_stabilizing: true,
      speed_variation_high: true,
      capture_ready: true,
      capture_blocked: true,
      ready_with_warnings: true,
    };
    const untranslated: string[] = [];
    try {
      for (const language of ["en", "nl"] as const) {
        await setLanguage(language);
        for (const checkKey of Object.keys(checkKeys)) {
          for (const reason of Object.keys(reasons)) {
            const [check] = readiness(false, [
              [
                checkKey as ReadinessCheck["check_key"],
                "fail",
                reason as ReadinessReason,
                { live_sensor_count: 2 },
              ],
            ]).checks;
            const text = checkDetail(check, activeT, formatInt, "kmh");
            if (/^[a-z_]+(\.[a-z_]+)+$/.test(text) || text.includes("{")) {
              untranslated.push(`${language} ${checkKey}/${reason}: ${text}`);
            }
          }
        }
      }
    } finally {
      await setLanguage("en");
    }
    expect(untranslated).toEqual([]);
  });

  test("names the minimum cruise speed in the speed unit", () => {
    const [tooLow] = readiness(false, [
      ["speed_stable", "fail", "speed_too_low", { minimum_speed_kmh: 30 }],
    ]).checks;
    expect(checkDetail(tooLow, t, formatInt, "kmh")).toBe(
      'dashboard.capture_readiness.speed_stable.speed_too_low:{"minimumSpeed":"30 speed.unit.kmh"}',
    );
    expect(checkDetail(tooLow, t, formatInt, "mps")).toBe(
      'dashboard.capture_readiness.speed_stable.speed_too_low:{"minimumSpeed":"8 speed.unit.mps"}',
    );
  });

  test("the setup checklist lists only checks that are not passing", () => {
    expect(
      checklist(NOT_READY, true, t, formatInt, "kmh").map(
        (item) => item.checkKey,
      ),
    ).toEqual(["reference_ready", "speed_stable"]);
    expect(checklist(null, false, t, formatInt, "kmh")).toEqual([]);
  });
});

describe("capability line", () => {
  const marks = (model: ReturnType<typeof capabilityModel>) =>
    model?.items.map((item) => [
      item.family,
      item.mark,
      item.note,
      item.fix?.target ?? null,
    ]);

  test("is absent without an active car", () => {
    expect(capabilityModel(null, null, "80 km/h", null, t)).toBeNull();
  });

  test("marks tested, estimated and untested families with their fix", () => {
    const model = capabilityModel(
      {
        wheel: "ok",
        driveline: "missing_final_drive",
        engine: "estimated_top_gear",
      },
      null,
      "80 km/h",
      null,
      t,
    );
    expect(marks(model)).toEqual([
      ["wheel", "ok", null, null],
      ["driveline", "no", "capabilities.driveline.missing_final_drive", "cars"],
      [
        "engine",
        "caveat",
        "capabilities.engine.estimated_top_gear",
        "speed_source",
      ],
    ]);
    expect(model?.manualNote).toBeNull();
    expect(
      marks(
        capabilityModel(
          { wheel: "ok", driveline: "ok", engine: "measured" },
          null,
          "80 km/h",
          null,
          t,
        ),
      )?.map(([, mark]) => mark),
    ).toEqual(["ok", "ok", "ok"]);
  });

  test("an EV's driveline is its motor and its engine is not applicable", () => {
    const model = capabilityModel(
      { wheel: "ok", driveline: "ok", engine: "not_applicable" },
      "EV",
      "80 km/h",
      null,
      t,
    );
    expect(
      model?.items.map((item) => [item.label, item.mark, item.note, item.fix]),
    ).toEqual([
      ["capabilities.family.wheel", "ok", null, null],
      ["capabilities.family.motor", "ok", null, null],
      [
        "capabilities.family.combustion_engine",
        "na",
        "capabilities.engine.not_applicable",
        null,
      ],
    ]);
    // A plug-in hybrid's estimate points to OBD-II, which shows when it ran.
    expect(
      capabilityModel(
        { wheel: "ok", driveline: "ok", engine: "hybrid_estimated" },
        "PHEV",
        "80 km/h",
        null,
        t,
      )?.items[2],
    ).toMatchObject({
      label: "capabilities.family.engine",
      mark: "caveat",
      fix: {
        target: "speed_source",
        label: "dashboard.capabilities.fix.engine.hybrid_estimated",
      },
    });
  });

  test("a typed-in speed tests each family only at that speed and says so once", () => {
    const model = capabilityModel(
      {
        wheel: "manual_speed",
        driveline: "manual_speed",
        engine: "manual_speed",
      },
      null,
      "80 km/h",
      null,
      t,
    );
    expect(
      model?.items.map((item) => [item.mark, item.note, item.fix]),
    ).toEqual([
      ["caveat", "capabilities.wheel.manual_speed", null],
      ["caveat", "capabilities.driveline.manual_speed", null],
      ["caveat", "capabilities.engine.manual_speed", null],
    ]);
    expect(model?.manualNote).toBe(
      'dashboard.capabilities.manual_note:{"speed":"80 km/h"}',
    );
    // GPS was chosen but has no receiver: say so instead of "speed is typed in".
    expect(
      capabilityModel(
        {
          wheel: "manual_speed",
          driveline: "manual_speed",
          engine: "manual_speed",
        },
        null,
        "80 km/h",
        "No GPS receiver found",
        t,
      )?.manualNote,
    ).toBe(
      'dashboard.capabilities.fallback_note:{"reason":"No GPS receiver found","speed":"80 km/h"}',
    );
  });
});

describe("guidedTestModel", () => {
  const recordingRun: RecordingStatusPayload = {
    ...IDLE_STATUS,
    enabled: true,
    run_id: "run-1",
  };
  const states = (model: ReturnType<typeof guidedTestModel>) =>
    model.steps.map((step) => step.state);

  test("previews every step while parked, and runs only while a run records", () => {
    const parked = guidedTestModel(IDLE_STATUS, "kmh", false, null, t);
    expect(parked.mode).toBe("preview");
    expect(states(parked)).toEqual(["todo", "todo", "todo", "todo"]);
    expect(parked.steps.every((step) => step.instruction !== "")).toBe(true);
    // Nothing to start or move on to until the run records.
    expect(parked.action).toBeNull();
    expect(parked.current).toBeNull();
    // A step left over from the last run is not shown as in progress.
    expect(
      guidedTestModel(
        { ...IDLE_STATUS, guided_phase: "hold" },
        "kmh",
        false,
        null,
        t,
      ).current,
    ).toBeNull();

    expect(guidedTestModel(recordingRun, "kmh", false, null, t).mode).toBe(
      "active",
    );
  });

  test("with a typed-in speed, says no step can be checked instead of offering the test", () => {
    for (const status of [IDLE_STATUS, recordingRun]) {
      const model = guidedTestModel(status, "kmh", false, null, t, true);
      expect(model.typedInNote).toBe("dashboard.guided.typed_in_note");
      expect(model.action).toBeNull();
    }
    expect(
      guidedTestModel(recordingRun, "kmh", false, null, t).typedInNote,
    ).toBeNull();
  });

  test("offers to start with the sweep before any step", () => {
    const model = guidedTestModel(recordingRun, "kmh", false, null, t);

    expect(states(model)).toEqual(["todo", "todo", "todo", "todo"]);
    expect(model.action).toEqual({
      label: "dashboard.guided.start",
      phase: "sweep",
    });
    expect(model.current).toBeNull();
    expect(model.finished).toBe(false);
  });

  test("asks for a tire warm-up off the recording before step 1, and drops it once the steps begin", () => {
    const vars = '{"km":20,"minutes":15,"speed":"40","unit":"speed.unit.kmh"}';
    // Parked: how to warm the tires up before recording.
    expect(guidedTestModel(IDLE_STATUS, "kmh", false, null, t).warmUp).toBe(
      `dashboard.guided.warm_up.instruction:${vars}`,
    );
    // Recording, before Start: the check that it was done before the run.
    expect(guidedTestModel(recordingRun, "kmh", false, null, t).warmUp).toBe(
      `dashboard.guided.warm_up.check:${vars}`,
    );
    // The threshold speed follows the speed unit.
    expect(
      guidedTestModel(IDLE_STATUS, "mps", false, null, t).warmUp,
    ).toContain('"speed":"11"');
    const started = guidedTestModel(
      { ...recordingRun, guided_phase: "sweep" },
      "kmh",
      false,
      null,
      t,
    );
    expect(started.warmUp).toBeNull();
    const finished = guidedTestModel(
      {
        ...recordingRun,
        guided_phases_completed: ["sweep", "hold", "coast_down", "brake"],
      },
      "kmh",
      false,
      null,
      t,
    );
    expect(finished.warmUp).toBeNull();
    // Nothing to confirm when the test can't start on a typed-in speed.
    expect(
      guidedTestModel(recordingRun, "kmh", false, null, t, true).warmUp,
    ).toBeNull();
  });

  test("walks sweep, hold, the neutral coast-down, then the firm stops, then finishes", () => {
    const hold = guidedTestModel(
      {
        ...recordingRun,
        guided_phase: "hold",
        guided_phases_completed: ["sweep"],
      },
      "kmh",
      false,
      null,
      t,
    );
    expect(states(hold)).toEqual(["done", "current", "todo", "todo"]);
    // Next moves to the card at the top; the recording card has no button.
    expect(hold.action).toBeNull();
    expect(hold.current).toMatchObject({
      phase: "hold",
      label: 'dashboard.guided.step_label:{"n":2,"total":4}',
      title: "dashboard.guided.hold.title",
      progress: null,
    });
    expect(hold.current?.short).toMatch(/^dashboard\.guided\.hold\.short:/);
    expect(hold.current?.action).toEqual({
      label:
        'dashboard.guided.next:{"step":"dashboard.guided.coast_down.title"}',
      phase: "coast_down",
    });

    const coast = guidedTestModel(
      {
        ...recordingRun,
        guided_phase: "coast_down",
        guided_phases_completed: ["sweep", "hold"],
      },
      "kmh",
      false,
      null,
      t,
    );
    expect(states(coast)).toEqual(["done", "done", "current", "todo"]);
    expect(coast.current?.action).toEqual({
      label: 'dashboard.guided.next:{"step":"dashboard.guided.brake.title"}',
      phase: "brake",
    });

    const brake = guidedTestModel(
      {
        ...recordingRun,
        guided_phase: "brake",
        guided_phases_completed: ["sweep", "hold", "coast_down"],
      },
      "kmh",
      false,
      null,
      t,
    );
    expect(states(brake)).toEqual(["done", "done", "done", "current"]);
    expect(brake.current?.progress).toBe(
      'dashboard.guided.brake.progress:{"n":0,"total":3}',
    );
    expect(brake.current?.action).toEqual({
      label: "dashboard.guided.finish",
      phase: null,
    });
  });

  test("counts the firm stops the brake step captured, live", () => {
    const progress = (stops: number, phase: "brake" | null = "brake") =>
      guidedTestModel(
        {
          ...recordingRun,
          guided_phase: phase,
          guided_phases_completed:
            phase === null
              ? ["sweep", "hold", "coast_down", "brake"]
              : ["sweep", "hold", "coast_down"],
          guided_brake_stops: stops,
        },
        "kmh",
        false,
        null,
        t,
      ).steps.map((step) => step.progress);

    expect(progress(0)).toEqual([
      null,
      null,
      null,
      'dashboard.guided.brake.progress:{"n":0,"total":3}',
    ]);
    expect(progress(2)[3]).toBe(
      'dashboard.guided.brake.progress:{"n":2,"total":3}',
    );
    // Enough stops: the step says so.
    expect(progress(3)[3]).toBe(
      'dashboard.guided.brake.progress_done:{"n":3,"total":3}',
    );
    // A finished test still shows what the brake step captured.
    expect(progress(1, null)[3]).toBe(
      'dashboard.guided.brake.progress:{"n":1,"total":3}',
    );
  });

  test("restores a finished guided test from the server's completed steps", () => {
    const model = guidedTestModel(
      {
        ...recordingRun,
        guided_phases_completed: ["sweep", "hold", "coast_down", "brake"],
      },
      "kmh",
      false,
      null,
      t,
    );

    expect(model.finished).toBe(true);
    expect(states(model)).toEqual(["done", "done", "done", "done"]);
    expect(model.action).toBeNull();
    expect(model.current).toBeNull();
  });

  test("an EV skips the neutral coast-down and the top-gear advice", async () => {
    const model = guidedTestModel(
      {
        ...recordingRun,
        guided_phase: "hold",
        guided_phases_completed: ["sweep"],
      },
      "kmh",
      false,
      "EV",
      activeT,
    );
    expect(model.steps.map((step) => step.phase)).toEqual([
      "sweep",
      "hold",
      "brake",
    ]);
    expect(model.current?.action).toEqual({
      label: "Next: Firm stops",
      phase: "brake",
    });
    expect(model.current?.short).toBe(
      "Hold a steady speed where it vibrates most, about 20 s.",
    );
    expect(model.hint).toContain("no coast-down step");
    // Regenerative braking spares the discs: the stops must use them.
    expect(model.steps[2].instruction).toContain("regenerative braking");
    for (const step of model.steps) {
      expect(step.instruction).not.toMatch(/top gear|neutral|\{\w+\}/);
    }
    const sweep = guidedTestModel(
      { ...recordingRun, guided_phase: "sweep" },
      "kmh",
      false,
      "EV",
      activeT,
    );
    expect(sweep.current?.short).toBe("Speed up smoothly from 50 to 120 km/h.");
    expect(
      guidedTestModel(
        {
          ...recordingRun,
          guided_phases_completed: ["sweep", "hold", "brake"],
        },
        "kmh",
        false,
        "EV",
        t,
      ).finished,
    ).toBe(true);
  });

  test("asks before Stop only while a guided step is in progress", () => {
    const model = (status: RecordingStatusPayload) =>
      guidedTestModel(status, "kmh", false, null, t);

    expect(stopConfirmation(model(recordingRun), t)).toBeNull();
    expect(
      stopConfirmation(
        model({
          ...recordingRun,
          guided_phase: "brake",
          guided_phases_completed: ["sweep", "hold", "coast_down"],
        }),
        t,
      ),
    ).toBe(
      'dashboard.guided.confirm_stop:{"step":"dashboard.guided.brake.title","label":"dashboard.guided.step_label:{\\"n\\":4,\\"total\\":4}"}',
    );
    expect(
      stopConfirmation(
        model({
          ...recordingRun,
          guided_phases_completed: ["sweep", "hold", "coast_down", "brake"],
        }),
        t,
      ),
    ).toBeNull();
  });

  test("disables the button while a request is in flight", () => {
    expect(guidedTestModel(recordingRun, "kmh", true, null, t).disabled).toBe(
      true,
    );
  });

  test.each([
    {
      language: "en",
      unit: "kmh",
      sweep: "from about 50 to 120 km/h,",
      coast: "about 30 km/h slower",
      brake: "brake firmly from about 80 to 20 km/h,",
      short: "brake firmly from 80 to 20 km/h, 3 times.",
    },
    {
      language: "en",
      unit: "mps",
      sweep: "from about 14 to 33 m/s,",
      coast: "about 8 m/s slower",
      brake: "brake firmly from about 22 to 6 m/s,",
      short: "brake firmly from 22 to 6 m/s, 3 times.",
    },
    {
      language: "nl",
      unit: "kmh",
      sweep: "van ongeveer 50 naar 120 km/u,",
      coast: "ongeveer 30 km/u langzamer",
      brake: "stevig af van ongeveer 80 tot 20 km/u,",
      short: "rem 3 keer stevig af van 80 tot 20 km/u.",
    },
    {
      language: "nl",
      unit: "mps",
      sweep: "van ongeveer 14 naar 33 m/s,",
      coast: "ongeveer 8 m/s langzamer",
      brake: "stevig af van ongeveer 22 tot 6 m/s,",
      short: "rem 3 keer stevig af van 22 tot 6 m/s.",
    },
  ] as const)(
    "names step speeds in the speed unit ($language, $unit)",
    async ({ language, unit, sweep, coast, brake, short }) => {
      await setLanguage(language);
      try {
        const model = guidedTestModel(recordingRun, unit, false, null, activeT);
        const [sweepStep, holdStep, coastStep, brakeStep] = model.steps;
        expect(sweepStep.instruction).toContain(sweep);
        expect(coastStep.instruction).toContain(coast);
        expect(brakeStep.instruction).toContain(brake);
        for (const step of model.steps) {
          expect(step.instruction).not.toMatch(/\{\w+\}/);
        }
        expect(holdStep.instruction).not.toMatch(/km\/h|km\/u|m\/s/);
        // The card at the top says the same in a few words.
        const braking = guidedTestModel(
          { ...recordingRun, guided_phase: "brake" },
          unit,
          false,
          null,
          activeT,
        );
        expect(braking.current?.short).toContain(short);
      } finally {
        await setLanguage("en");
      }
    },
  );
});
