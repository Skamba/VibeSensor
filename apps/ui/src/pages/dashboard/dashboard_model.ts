import type { GuidedPhase, RecordingStatusPayload } from "../../api/types";
import type { FuelType } from "../../capabilities";
import type { Feedback } from "../../components/feedback";
import { nearTieDominanceThreshold } from "../../constants";
import { fmt, formatInt, kmhInUnit, speedUnitText } from "../../format";
import { t } from "../../i18n";
import type { KeepAwakeMode } from "../../keep_awake";
import type {
  LiveSensor,
  LiveSpectra,
  RotationalSpeeds,
} from "../../live_store";
import { heardAtText } from "../../sensor_locations";
import type { CarSelectionState } from "../../settings_store";
import {
  type ChecklistItem,
  checkDetail,
  checklist,
  detailCount,
  findCheck,
  leadingCheck,
  type Readiness,
  type ReadinessCheck,
  type ReadinessReason,
  readinessSummary,
} from "./readiness";

/** Pure view models for the Live dashboard: overview, run health, recording. */

export type Variant = "muted" | "ok" | "warn" | "bad";

export type PendingAction = "starting" | "stopping" | null;
export type LoggingError = { kind: "error" | "unavailable"; message: string };
export type SummaryAction =
  | "open-history"
  | "open-cars"
  | "open-add-car"
  | "open-sensors"
  | "open-speed-source";

export interface LiveHealth {
  variant: Variant;
  text: string;
  summary: string;
}

/** A button that opens the page where the driver goes on. */
export interface ActionButton {
  action: SummaryAction;
  label: string;
}

export interface SummaryPanel {
  title: string;
  body: string;
  detail: string | null;
  action: ActionButton | null;
}

export interface RecordingModel {
  pillVariant: Variant;
  pillText: string;
  showPill: boolean;
  /** The run's state in a word, for the overview. */
  phaseText: string;
  summaryText: string;
  summaryPanel: SummaryPanel | null;
  runIdText: string;
  elapsedText: string;
  samplesText: string;
  checklist: ChecklistItem[] | null;
  /** Why Start is greyed out when the summary panel shows something else. */
  blockedReason: string | null;
  showStop: boolean;
  startDisabled: boolean;
  stopDisabled: boolean;
  setupMode: boolean;
}

export const IDLE_STATUS: RecordingStatusPayload = {
  enabled: false,
  run_id: null,
  write_error: null,
  analysis_in_progress: false,
  start_time_utc: null,
  samples_written: 0,
  samples_dropped: 0,
  raw_samples_written: 0,
  last_completed_run_id: null,
  last_completed_run_error: null,
  guided_brake_stops: 0,
  capture_readiness: null,
  no_data_timeout_s: 60,
};

/**
 * "m:ss" or "h:mm:ss" a run has recorded: the server's monotonic `elapsedS`
 * when its status arrived (`receivedAtMs`), plus browser time since then.
 * Never `start_time_utc`: the Pi wall clock is wrong until it is set.
 */
export function formatElapsed(
  elapsedS: number | null | undefined,
  receivedAtMs: number,
  nowMs: number,
): string {
  if (elapsedS == null || !Number.isFinite(elapsedS)) {
    return "--";
  }
  const total = Math.max(
    0,
    Math.floor(elapsedS + Math.max(0, nowMs - receivedAtMs) / 1000),
  );
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = String(total % 60).padStart(2, "0");
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, "0")}:${seconds}`
    : `${minutes}:${seconds}`;
}

/** Changes in these fields add or finish a run, so History must reload. */
export function runsAffected(
  previous: RecordingStatusPayload,
  next: RecordingStatusPayload,
): boolean {
  return (
    previous.enabled !== next.enabled ||
    previous.run_id !== next.run_id ||
    previous.analysis_in_progress !== next.analysis_in_progress ||
    previous.last_completed_run_id !== next.last_completed_run_id ||
    previous.last_completed_run_error !== next.last_completed_run_error
  );
}

/** No run going and nothing just recorded: readiness is what matters. */
export function isIdle(status: RecordingStatusPayload): boolean {
  return (
    !status.enabled &&
    !status.analysis_in_progress &&
    !status.last_completed_run_id
  );
}

/** The one-line run health shown on the overview and the shell status pill. */
export function liveHealth(input: {
  sensors: readonly LiveSensor[];
  locationOf: (sensor: LiveSensor) => string;
  status: RecordingStatusPayload;
  carActive: boolean;
}): LiveHealth {
  const { sensors, locationOf, status } = input;
  const attention = (summary: string): LiveHealth => ({
    variant: "warn",
    text: t("dashboard.health.attention"),
    summary,
  });
  if (status.write_error) {
    return {
      variant: "bad",
      text: t("dashboard.health.write_error"),
      summary: status.write_error,
    };
  }
  const connected = sensors.filter((sensor) => sensor.connected);
  if (!connected.length) {
    return {
      variant: "muted",
      text: t("dashboard.health.no_signal"),
      summary: t("dashboard.logging.waiting"),
    };
  }
  if (!input.carActive) {
    return attention(t("dashboard.logging.active_car_required"));
  }
  // Only recent loss: the cumulative `dropped_frames` never resets, so a single
  // lost frame used to keep this chip on "Needs attention" until a restart.
  const dropping = connected.filter(
    (sensor) => sensor.frame_loss_recent,
  ).length;
  if (dropping > 0) {
    return attention(t("dashboard.logging.frame_loss", { count: dropping }));
  }
  const unassigned = connected.filter((sensor) => !locationOf(sensor)).length;
  if (unassigned > 0) {
    return attention(t("dashboard.logging.unassigned", { count: unassigned }));
  }
  const offline = sensors.length - connected.length;
  if (offline > 0) {
    return attention(t("dashboard.logging.offline", { count: offline }));
  }
  if (status.enabled) {
    return {
      variant: "ok",
      text: t("dashboard.health.recording"),
      summary: t("dashboard.logging.running", {
        connected: formatInt(connected.length),
        assigned: formatInt(
          sensors.filter((sensor) => locationOf(sensor)).length,
        ),
      }),
    };
  }
  const readiness = status.capture_readiness ?? null;
  if (readiness && !readiness.is_ready) {
    return attention(readinessSummary(readiness));
  }
  return {
    variant: "ok",
    text: t("dashboard.health.ready"),
    summary: "",
  };
}

const FRESH_MULTIPLIER = 1.25;
const DELAYED_MULTIPLIER = 2.5;

/** Fresh/delayed/stale relative to the slowest sensor's frame cadence. */
export function classifyFreshness(
  ageMs: number,
  sensors: ReadonlyArray<Pick<LiveSensor, "frame_samples" | "sample_rate_hz">>,
): "fresh" | "delayed" | "stale" {
  const cadenceMs = Math.max(
    0,
    ...sensors.map(
      (sensor) => (sensor.frame_samples * 1000) / sensor.sample_rate_hz,
    ),
  );
  if (ageMs <= Math.ceil(cadenceMs * FRESH_MULTIPLIER)) {
    return "fresh";
  }
  return ageMs <= Math.ceil(cadenceMs * DELAYED_MULTIPLIER)
    ? "delayed"
    : "stale";
}

const SPEED_REFERENCE_PROBLEMS: ReadonlySet<ReadinessReason> = new Set([
  "speed_source_missing",
  "speed_source_not_live",
  "speed_source_fallback_active",
  "speed_sample_missing",
  "speed_sample_stale",
]);

/** A live stat for half a phone row: a short value, and a smaller detail under it. */
export interface StatText {
  value: string;
  detail: string | null;
}

export function freshness(
  sensors: readonly LiveSensor[],
  readiness: Readiness | null,
): StatText {
  const connected = sensors.filter((sensor) => sensor.connected);
  const ages = connected
    .map((sensor) => sensor.last_seen_age_ms)
    .filter(
      (age): age is number => typeof age === "number" && Number.isFinite(age),
    );
  if (!ages.length) {
    return { value: t("dashboard.data_freshness_none"), detail: null };
  }
  const reference = findCheck(readiness, "reference_ready");
  if (
    reference &&
    reference.state !== "pass" &&
    reference.reason_key != null &&
    SPEED_REFERENCE_PROBLEMS.has(reference.reason_key)
  ) {
    return {
      value: t("dashboard.data_freshness_sensors_only"),
      detail: t("dashboard.data_freshness_sensors_only_detail"),
    };
  }
  const ageMs = Math.max(...ages.map((age) => Math.max(0, age)));
  return {
    value: t(`dashboard.data_freshness_${classifyFreshness(ageMs, connected)}`),
    detail: t("status.age_ms_ago", { value: formatInt(ageMs) }),
  };
}

/** How long the strongest signal averages each sensor's level over (ms). */
export const STRONGEST_AVERAGE_MS = 5_000;

/** One live frame's level per sensor: its strongest peak in mg and that peak's dB above floor. */
export interface LevelFrame {
  atMs: number;
  levels: Readonly<Record<string, { mg: number; db: number }>>;
}

/** *history* plus the frame *spectra* brought at *nowMs*, less frames past the average. */
export function withLevelFrame(
  history: readonly LevelFrame[],
  spectra: LiveSpectra,
  nowMs: number,
): LevelFrame[] {
  const levels: Record<string, { mg: number; db: number }> = {};
  for (const [id, data] of Object.entries(spectra.sensors)) {
    const db = data.strength_metrics?.vibration_strength_db;
    if (
      Number.isFinite(data.peak_mg) &&
      typeof db === "number" &&
      Number.isFinite(db)
    ) {
      levels[id] = { mg: data.peak_mg, db };
    }
  }
  return [
    ...history.filter((frame) => frame.atMs > nowMs - STRONGEST_AVERAGE_MS),
    { atMs: nowMs, levels },
  ];
}

export interface StrongestSignal {
  /** The sensor that stands out; null when others are about as strong. */
  sensor: LiveSensor | null;
  /** The sensors about as strong as the strongest, itself included. */
  tied: number;
  mg: number;
  db: number;
}

/**
 * The connected sensor with the highest vibration level over the last few seconds.
 *
 * Sensors rank by mg, as the report ranks locations, and one stands out only
 * past the ratio the report's location scoring calls a tie: the road rings
 * every wheel alike, and a healthy car's strongest wheel is chance. Each
 * sensor's level is averaged in power over `STRONGEST_AVERAGE_MS`, its dB
 * above floor as a mean.
 */
export function strongestSensor(
  sensors: readonly LiveSensor[],
  history: readonly LevelFrame[],
): StrongestSignal | null {
  const rows: Array<{ sensor: LiveSensor; mg: number; db: number }> = [];
  for (const sensor of sensors) {
    if (!sensor.connected) {
      continue;
    }
    const levels = history.flatMap((frame) => frame.levels[sensor.id] ?? []);
    if (levels.length === 0) {
      continue;
    }
    const power =
      levels.reduce((sum, level) => sum + level.mg * level.mg, 0) /
      levels.length;
    const db = levels.reduce((sum, level) => sum + level.db, 0) / levels.length;
    rows.push({ sensor, mg: Math.sqrt(power), db });
  }
  rows.sort((left, right) => right.mg - left.mg);
  const top = rows[0];
  if (!top) {
    return null;
  }
  const tied = rows.filter(
    (row) => row.mg * nearTieDominanceThreshold > top.mg,
  ).length;
  return {
    sensor: tied > 1 ? null : top.sensor,
    tied,
    mg: top.mg,
    db: top.db,
  };
}

/**
 * The orders the last few seconds' spectra hear, each with the sensors that
 * hear it, strongest first. The server judges it by the report's own rule
 * (`heard_at` on each order band); the report still decides, over the whole
 * drive. Waiting while there are no order bands (no car or no speed).
 */
export function ordersHeard(
  speeds: RotationalSpeeds | null,
  sensorName: (sensorId: string) => string | null,
): string {
  const bands = speeds?.order_bands ?? [];
  if (bands.length === 0) {
    return t("dashboard.orders_heard_waiting");
  }
  const heard = bands.flatMap((band) => {
    const sensors = heardAtText(band.heard_at, sensorName);
    return sensors
      ? [t("dashboard.order_heard_at", { code: band.code, sensors })]
      : [];
  });
  return heard.join(" · ") || t("dashboard.orders_heard_none");
}

export function activeCarText(selection: CarSelectionState): string {
  switch (selection.kind) {
    case "loading":
      return t("dashboard.active_car_loading");
    case "no_cars":
      return t("dashboard.active_car_none_no_cars");
    case "no_active_car":
      return t("dashboard.active_car_none_blocked");
    default:
      return selection.car.name;
  }
}

/** The speed in the chosen unit, with its source (GPS, OBD2, typed-in) as the detail. */
export function speedText(
  speedMps: number | null,
  labelKey: string,
  fallbackReason: string | null = null,
): StatText {
  const unitText = speedUnitText();
  if (typeof speedMps !== "number" || !Number.isFinite(speedMps)) {
    return { value: t("speed.none", { unit: unitText }), detail: null };
  }
  return {
    value: t("speed.value", {
      unit: unitText,
      value: fmt(kmhInUnit(speedMps * 3.6), 1),
    }),
    detail: t(
      labelKey,
      fallbackReason ? { reason: fallbackReason } : undefined,
    ),
  };
}

function runIdText(status: RecordingStatusPayload): string {
  if (status.enabled && status.run_id) {
    return t("dashboard.logging.run_id", { runId: status.run_id });
  }
  const lastRunId = status.last_run_id ?? status.last_completed_run_id;
  return lastRunId
    ? t("dashboard.logging.last_run_id", { runId: lastRunId })
    : "";
}

/** The button to the settings that fix a failing check. */
function setupAction(check: ReadinessCheck): ActionButton | null {
  const action = (target: SummaryAction, key: string) => ({
    action: target,
    label: t(`dashboard.logging.blocked.setup.action.${key}`),
  });
  if (check.check_key === "sensors_ready") {
    return action("open-sensors", "sensors");
  }
  if (check.reason_key === "active_car_missing") {
    return action("open-cars", "cars");
  }
  return check.check_key === "reference_ready" ||
    check.reason_key === "speed_sample_missing"
    ? action("open-speed-source", "speed_source")
    : null;
}

/**
 * The likely cause when the live speed is missing: GPS has no receiver, or
 * its receiver is still waiting for a fix.
 */
export function liveSpeedHint(
  receiverMissing: boolean,
  fixWaitS: number | null,
): string | null {
  if (receiverMissing) {
    return `${t("speed.gps_no_receiver.title")}: ${t("speed.gps_no_receiver.body")}`;
  }
  return fixWaitS === null
    ? null
    : t("speed.gps_waiting_fix", { seconds: formatInt(Math.floor(fixWaitS)) });
}

/** The failing check that keeps Start greyed out, if any. */
function blockingCheck(readiness: Readiness | null): ReadinessCheck | null {
  return readiness?.is_ready === false
    ? (leadingCheck(readiness, "fail") ?? findCheck(readiness, "capture_ready"))
    : null;
}

export interface RecordingInputs {
  status: RecordingStatusPayload;
  pending: PendingAction;
  carActive: boolean;
  /** The setup card on Live lists the missing car, speed source or sensors. */
  setupIncomplete: boolean;
  /** What the overview says about the run (`liveHealth`). */
  healthText: string;
  /** Why the live speed is missing, if known (`liveSpeedHint`). */
  speedHint: string | null;
  /** Elapsed time of the run being recorded, or of the one that just finished. */
  elapsedText: string;
}

const EMPTY_RECORDING = {
  showPill: false,
  summaryText: "",
  summaryPanel: null,
  runIdText: "",
  elapsedText: "--",
  samplesText: "--",
  checklist: null,
  blockedReason: null,
  showStop: false,
  startDisabled: true,
  stopDisabled: true,
  setupMode: false,
};

/** The recording card for the current server status and pending action. */
export function recordingModel(input: RecordingInputs): RecordingModel {
  const { status, pending, elapsedText } = input;
  const readiness = status.capture_readiness ?? null;
  const base = {
    ...EMPTY_RECORDING,
    runIdText: runIdText(status),
    samplesText: formatInt(status.raw_samples_written ?? 0),
  };
  const state = (pillVariant: Variant, key: string) => {
    const text = t(`dashboard.recording_phase.${key}`);
    return { pillVariant, pillText: text, phaseText: text };
  };
  if (pending === "starting") {
    return {
      ...base,
      ...state("muted", "starting"),
      showPill: true,
      summaryText: t("dashboard.logging.starting"),
    };
  }
  if (pending === "stopping") {
    return {
      ...base,
      ...state("warn", "stopping"),
      showPill: true,
      summaryText: t("dashboard.logging.stopping"),
      elapsedText,
      showStop: true,
    };
  }
  if (status.enabled) {
    return {
      ...base,
      ...state("ok", "recording"),
      ...(status.write_error && {
        pillVariant: "bad" as const,
        pillText: status.write_error,
        phaseText: t("dashboard.health.attention"),
        showPill: true,
      }),
      summaryText: input.healthText,
      elapsedText,
      showStop: true,
      stopDisabled: false,
    };
  }
  const blocked = blockingCheck(readiness);
  // The checks see only that the speed is missing; the hint says why.
  const speedHint =
    blocked?.check_key === "reference_ready" &&
    blocked.reason_key !== "active_car_missing"
      ? input.speedHint
      : null;
  if (status.analysis_in_progress || status.last_completed_run_id) {
    const key = status.analysis_in_progress ? "processing" : "saved";
    const text = `dashboard.logging.${key}`;
    return {
      ...base,
      ...state(status.analysis_in_progress ? "warn" : "ok", key),
      // The counters describe the run stopped since the server started, if any.
      samplesText: status.last_run_id ? base.samplesText : "--",
      summaryPanel: {
        title: t(`${text}.title`),
        body: t(`${text}.body`),
        detail: t(`${text}.detail`),
        action: { action: "open-history", label: t(`${text}.action`) },
      },
      elapsedText,
      blockedReason:
        blocked &&
        t("dashboard.logging.start_blocked", {
          reason: [checkDetail(blocked), speedHint].filter(Boolean).join(" "),
        }),
      startDisabled: !readiness?.is_ready,
    };
  }
  // The setup card names the missing car, speed source or sensors, with its fix.
  if (!input.carActive) {
    return { ...base, ...state("warn", "blocked"), setupMode: true };
  }
  const items = input.setupIncomplete
    ? []
    : checklist(readiness, blocked !== null);
  return {
    ...base,
    ...(blocked ? state("muted", "preparing") : state("ok", "ready")),
    summaryText: blocked ? "" : readinessSummary(readiness) || input.healthText,
    summaryPanel:
      blocked && !input.setupIncomplete
        ? {
            title: t("dashboard.logging.blocked.setup.title"),
            body: checkDetail(blocked),
            detail: speedHint,
            action: setupAction(blocked),
          }
        : null,
    checklist: items.length ? items : null,
    startDisabled: !readiness?.is_ready,
    setupMode: blocked !== null,
  };
}

/** Notices at the top of Live that a driver must see at a glance. */
export interface DriveAlerts {
  /** Recording, but no sensor data for a while: the run stops if it stays away. */
  sensorSilent: Feedback | null;
  /** Why the last run stopped by itself; kept until the next run starts. */
  stopNotice: Feedback | null;
  /** While recording: keep the screen on; `detail` says how (auto-lock to Never). */
  keepAwakeHint: { body: string; detail: string } | null;
}

/** A few seconds without data is normal Wi-Fi jitter; longer is worth a look. */
const SENSOR_SILENT_NOTICE_S = 5;

export function driveAlerts(input: {
  status: RecordingStatusPayload;
  keepAwake: KeepAwakeMode;
}): DriveAlerts {
  const { status } = input;
  const timeoutS = status.no_data_timeout_s;
  const silentS = status.enabled ? (status.no_data_s ?? null) : null;
  const sensorSilent: Feedback | null =
    silentS !== null && silentS >= SENSOR_SILENT_NOTICE_S
      ? {
          title: t("dashboard.logging.sensor_silent.title"),
          body: t("dashboard.logging.sensor_silent.body", {
            seconds: formatInt(Math.round(silentS)),
            remaining: formatInt(Math.max(0, Math.round(timeoutS - silentS))),
          }),
          tone: "error",
        }
      : null;
  let stopNotice: Feedback | null = null;
  if (!status.enabled && status.last_stop_reason === "no_data_timeout") {
    stopNotice = {
      title: t("dashboard.logging.auto_stopped_no_data.title"),
      body: t("dashboard.logging.auto_stopped_no_data.body", {
        seconds: formatInt(Math.round(timeoutS)),
      }),
      tone: "error",
    };
  } else if (!status.enabled && status.last_stop_reason === "max_duration") {
    stopNotice = {
      body: t("dashboard.logging.auto_stopped_max_duration"),
      tone: "info",
    };
  }
  return {
    sensorSilent,
    stopNotice,
    keepAwakeHint:
      status.enabled && input.keepAwake !== "wake-lock"
        ? {
            body: t("dashboard.logging.keep_awake_hint"),
            detail: t("dashboard.logging.keep_awake_detail"),
          }
        : null,
  };
}

/** Replaces the recording card when the status cannot be read or an action failed. */
export function withLoggingError(
  model: RecordingModel,
  error: LoggingError,
): RecordingModel {
  const unavailable = t("status.unavailable");
  if (error.kind === "unavailable") {
    return {
      ...EMPTY_RECORDING,
      pillVariant: "bad",
      pillText: unavailable,
      showPill: true,
      phaseText: unavailable,
      summaryText: unavailable,
    };
  }
  const message = error.message || unavailable;
  return {
    ...model,
    pillVariant: "bad",
    pillText: message,
    showPill: true,
    summaryText: message,
    summaryPanel: null,
  };
}

// --- First-run setup and the action bar -----------------------------------------

export type SetupStepKey = "car" | "speed" | "sensors";

export interface SetupStep {
  key: SetupStepKey;
  /** `current` is the first step still to do; later ones are `todo`. */
  state: "done" | "current" | "todo";
  title: string;
  status: string;
  action: ActionButton | null;
}

export interface SetupModel {
  steps: SetupStep[];
  /** The first step still to do; `null` once the car, speed and sensors are set. */
  next: SetupStep | null;
}

export interface SetupInputs {
  carSelection: CarSelectionState;
  readiness: Readiness | null;
  /** Live sensors connected right now. */
  connected: number;
  /** The chosen source when it gives a speed, e.g. "GPS" or "Typed in: 80 km/h". */
  speedDoneText: string;
  /** Why the speed is missing (no GPS receiver, waiting for a fix), if known. */
  speedHint: string | null;
}

/**
 * The three things a first recording needs, in the order to set them up:
 * an active car, a speed source that gives a speed, and live sensors that all
 * have a location. Frame loss or drifting clocks are not setup steps; the
 * readiness list explains those. `null` until the cars and the readiness are
 * known.
 */
export function setupModel(input: SetupInputs): SetupModel | null {
  const { carSelection, readiness } = input;
  if (carSelection.kind === "loading" || readiness === null) {
    return null;
  }
  const action = (
    target: SummaryAction,
    key: string,
    vars?: Record<string, unknown>,
  ) => ({ action: target, label: t(`dashboard.setup.action.${key}`, vars) });
  const carDone = carSelection.kind === "active";
  const car = {
    key: "car" as const,
    done: carDone,
    status:
      carSelection.kind === "active"
        ? carSelection.car.name
        : t(`dashboard.setup.car.${carSelection.kind}`),
    action:
      carSelection.kind === "no_cars"
        ? action("open-add-car", "add_car")
        : action("open-cars", "choose_car"),
  };
  const reference = findCheck(readiness, "reference_ready");
  const speedProblem =
    reference?.state === "fail" &&
    reference.reason_key !== "active_car_missing";
  const speedUnknown = reference?.reason_key === "active_car_missing";
  const speedDetail = speedProblem
    ? [checkDetail(reference), input.speedHint].filter(Boolean).join(" ")
    : "";
  const speed = {
    key: "speed" as const,
    done: !speedProblem && !speedUnknown,
    status: speedProblem
      ? speedDetail
      : speedUnknown
        ? t("dashboard.setup.speed.after_car")
        : input.speedDoneText,
    action: action("open-speed-source", "speed_source"),
  };
  const sensorsCheck = findCheck(readiness, "sensors_ready");
  const sensorsReason =
    sensorsCheck?.state === "fail" ? (sensorsCheck.reason_key ?? "") : "";
  const unplaced =
    sensorsCheck && sensorsReason === "sensor_locations_missing"
      ? Math.max(1, detailCount(sensorsCheck, "unassigned_sensor_count"))
      : 0;
  const sensorsDone =
    sensorsReason !== "no_live_sensors" &&
    sensorsReason !== "sensor_locations_missing";
  const sensors = {
    key: "sensors" as const,
    done: sensorsDone,
    status:
      sensorsDone || !sensorsCheck
        ? t("dashboard.setup.sensors.done", {
            count: input.connected,
          })
        : checkDetail(sensorsCheck),
    action: unplaced
      ? action("open-sensors", "place_sensors", { count: unplaced })
      : action("open-sensors", "sensors"),
  };
  const firstOpen = [car, speed, sensors].findIndex((step) => !step.done);
  const steps = [car, speed, sensors].map(
    (step, index): SetupStep => ({
      key: step.key,
      state: step.done ? "done" : index === firstOpen ? "current" : "todo",
      title: t(`dashboard.setup.${step.key}.title`),
      status: step.status,
      action: step.done ? null : step.action,
    }),
  );
  return { steps, next: firstOpen < 0 ? null : steps[firstOpen] };
}

export type ActionBarButton =
  | { kind: "start"; label: string; disabled: boolean }
  | { kind: "stop"; label: string; disabled: boolean }
  | ({ kind: "open" } & ActionButton);

export interface ActionBarModel {
  state:
    | "checking"
    | "setup"
    | "blocked"
    | "ready"
    | "starting"
    | "recording"
    | "stopping"
    | "after"
    | "unavailable";
  title: string;
  /** "m:ss" recorded so far, while recording. */
  elapsed: string | null;
  detail: string | null;
  /** The detail is an error (a failed start or stop, a write error). */
  error: boolean;
  primary: ActionBarButton;
  secondary: ActionBarButton | null;
}

/**
 * The one next thing to do on Live, for the bar at the bottom of a phone
 * screen (inside the recording card on a wide screen): finish a setup step,
 * start, stop with the elapsed time, or open the run just recorded.
 */
export function actionBarModel(input: {
  status: RecordingStatusPayload;
  pending: PendingAction;
  recording: RecordingModel;
  setup: SetupModel | null;
  error: LoggingError | null;
}): ActionBarModel {
  const { status, pending, recording, setup, error } = input;
  const start = (disabled: boolean): ActionBarButton => ({
    kind: "start",
    label: t("dashboard.start_recording"),
    disabled,
  });
  const failure =
    error?.kind === "error" ? recording.pillText : status.write_error || null;
  const bar = (
    state: ActionBarModel["state"],
    title: string,
    primary: ActionBarButton,
    rest: Partial<ActionBarModel> = {},
  ): ActionBarModel => ({
    state,
    title,
    elapsed: null,
    detail: failure,
    error: failure !== null,
    primary,
    secondary: null,
    ...rest,
  });
  if (error?.kind === "unavailable") {
    return bar("unavailable", t("status.unavailable"), start(true));
  }
  if (pending === "starting") {
    return bar("starting", t("dashboard.bar.starting"), start(true));
  }
  if (recording.showStop) {
    const stopping = pending === "stopping";
    return bar(
      stopping ? "stopping" : "recording",
      t(stopping ? "dashboard.bar.stopping" : "dashboard.bar.recording"),
      {
        kind: "stop",
        label: t("dashboard.stop_recording"),
        disabled: recording.stopDisabled,
      },
      { elapsed: recording.elapsedText },
    );
  }
  if (status.analysis_in_progress || status.last_completed_run_id) {
    return bar(
      "after",
      t(
        status.analysis_in_progress
          ? "dashboard.bar.analyzing"
          : "dashboard.bar.saved",
      ),
      {
        kind: "open",
        action: "open-history",
        label: t("dashboard.logging.saved.action"),
      },
      { secondary: start(recording.startDisabled) },
    );
  }
  const next = setup?.next;
  if (setup && next?.action) {
    return bar(
      "setup",
      t("dashboard.bar.setup_step", {
        n: setup.steps.indexOf(next) + 1,
        total: setup.steps.length,
        step: next.title,
      }),
      { kind: "open", ...next.action },
    );
  }
  if (status.capture_readiness == null) {
    return bar("checking", t("dashboard.bar.checking"), start(true));
  }
  if (recording.startDisabled) {
    return bar("blocked", t("dashboard.bar.not_ready"), start(true), {
      detail:
        failure ??
        recording.blockedReason ??
        recording.summaryPanel?.body ??
        null,
    });
  }
  return bar("ready", t("dashboard.bar.ready"), start(false));
}

// --- Guided test drive ---------------------------------------------------------

/**
 * Sweep, hold, a neutral coast-down, then firm stops for the brake check: the
 * order the driver does them in.
 */
/** Speeds the guided test drive names (km/h); shown in the driver's speed unit. */
const GUIDED_SWEEP_FROM_KMH = 50;
const GUIDED_SWEEP_TO_KMH = 120;
const GUIDED_COAST_DROP_KMH = 30;
/**
 * The brake step's firm stops, at speeds an ordinary road allows. The braking
 * rule smears a stop's ends over its +-2.5 s slope window, so a stop counts only
 * when it sheds about 50 km/h at 0.2 g (45 from 0.22 g); from 80 to 20 km/h
 * sheds 60, so a driver who starts at 75 or stops at 25 still counts. It lasts
 * 5-8.5 s at 0.2-0.35 g, and three stops give the brake check ample braking
 * spectra (docs/analysis_pipeline.md).
 */
const GUIDED_BRAKE_FROM_KMH = 80;
const GUIDED_BRAKE_TO_KMH = 20;
const GUIDED_BRAKE_STOPS = 3;
/**
 * The warm-up the guided test asks for before step 1, off the recording.
 * Tires flat-spotted by parking shake at the wheel orders and fade over the
 * first ~20 km (docs/simulator_realism.md "Parking flat spots"); below about
 * 38 km/h that comb can pass for an engine or driveline order
 * (docs/metrics.md).
 */
const GUIDED_WARM_UP_KM = 20;
const GUIDED_WARM_UP_MINUTES = 15;
const GUIDED_WARM_UP_ABOVE_KMH = 40;

const GUIDED_STEPS: readonly GuidedPhase[] = [
  "sweep",
  "hold",
  "coast_down",
  "brake",
];
/** An EV has no neutral that decouples its motor, so it skips the coast-down. */
const GUIDED_STEPS_EV: readonly GuidedPhase[] = ["sweep", "hold", "brake"];

export interface GuidedStep {
  phase: GuidedPhase;
  label: string;
  title: string;
  instruction: string;
  /** The brake step's firm stops counted so far, once it has started. */
  progress: string | null;
  state: "done" | "current" | "todo";
}

/** The step in progress, for the large card at the top of Live. */
export interface GuidedCurrentStep extends GuidedStep {
  /** A glanceable version of the instruction. */
  short: string;
  /** The next step to start, or `null` to finish the guided test. */
  action: { label: string; phase: GuidedPhase | null };
}

export interface GuidedTestModel {
  /**
   * `preview` lists the steps to read while parked; `active` is the guided
   * test of the run being recorded.
   */
  mode: "hidden" | "preview" | "active";
  hint: string;
  finished: boolean;
  steps: GuidedStep[];
  /**
   * The tire warm-up before step 1: how to do it while parked, then, once
   * recording and before Start, the check that it was done before the run
   * began (the whole run is analyzed, so a warm-up inside it would count).
   * `null` once the steps begin, or while recording on a typed-in speed.
   */
  warmUp: string | null;
  /**
   * Starts the guided test, before any step, and confirms the tires are warm;
   * `current.action` moves on from there.
   */
  action: { label: string; phase: GuidedPhase } | null;
  current: GuidedCurrentStep | null;
  disabled: boolean;
  /**
   * With a typed-in speed no step can show in the run (each needs live speed),
   * so this says so in place of offering the guided test; `null` otherwise.
   */
  typedInNote: string | null;
}

function warmUpText(kind: "instruction" | "check"): string {
  return t(`dashboard.guided.warm_up.${kind}`, {
    km: GUIDED_WARM_UP_KM,
    minutes: GUIDED_WARM_UP_MINUTES,
    speed: fmt(kmhInUnit(GUIDED_WARM_UP_ABOVE_KMH), 0),
    unit: speedUnitText(),
  });
}

function guidedText(
  phase: GuidedPhase,
  kind: "instruction" | "short",
  electric: boolean,
): string {
  const speed = (kmh: number) => fmt(kmhInUnit(kmh), 0);
  // Only the sweep (top gear) and the brake step (regen) read differently in an EV.
  const ev = electric && (kind === "instruction" || phase === "sweep");
  return t(`dashboard.guided.${phase}.${kind}${ev ? "_ev" : ""}`, {
    from: speed(GUIDED_SWEEP_FROM_KMH),
    to: speed(GUIDED_SWEEP_TO_KMH),
    drop: speed(GUIDED_COAST_DROP_KMH),
    brakeFrom: speed(GUIDED_BRAKE_FROM_KMH),
    brakeTo: speed(GUIDED_BRAKE_TO_KMH),
    stops: GUIDED_BRAKE_STOPS,
    unit: speedUnitText(),
  });
}

/**
 * How many firm stops the server counted in the brake step, by the analysis's
 * own braking rule (`guided_brake_stops`).
 */
function brakeProgress(stops: number): string {
  const vars = { n: stops, total: GUIDED_BRAKE_STOPS };
  return stops >= GUIDED_BRAKE_STOPS
    ? t("dashboard.guided.brake.progress_done", vars)
    : t("dashboard.guided.brake.progress", vars);
}

/**
 * The optional guided test drive. While parked, Live previews its steps so the
 * driver can read them before setting off. While a run records, the server
 * reports the step in progress, the steps completed so far and the brake
 * step's firm stops, so the guided test survives a page reload mid-run; the
 * step in progress also gets a short card with the Next button at the top of
 * Live. Before step 1 it asks for a tire warm-up off the recording, since
 * parking flat spots fade only over the first ~20 km. An EV drives without
 * top gear or neutral: its steps are the sweep, the hold and the firm stops
 * (docs/user_journeys.md §5.3).
 */
export function guidedTestModel(
  status: RecordingStatusPayload,
  busy: boolean,
  fuelType: FuelType,
  typedInSpeed = false,
): GuidedTestModel {
  const electric = fuelType === "EV";
  const order = electric ? GUIDED_STEPS_EV : GUIDED_STEPS;
  const recording = status.enabled && Boolean(status.run_id);
  const current = recording ? (status.guided_phase ?? null) : null;
  const completed = recording ? (status.guided_phases_completed ?? []) : [];
  const finished =
    current === null && order.every((step) => completed.includes(step));
  const index = current ? order.indexOf(current) : finished ? order.length : -1;
  const title = (phase: GuidedPhase) => t(`dashboard.guided.${phase}.title`);
  const steps = order.map((phase, i) => {
    const state: GuidedStep["state"] =
      i < index ? "done" : i === index ? "current" : "todo";
    return {
      phase,
      label: t("dashboard.guided.step_label", {
        n: i + 1,
        total: order.length,
      }),
      title: title(phase),
      instruction: guidedText(phase, "instruction", electric),
      progress:
        phase === "brake" && state !== "todo"
          ? brakeProgress(status.guided_brake_stops)
          : null,
      state,
    };
  });
  let currentStep: GuidedCurrentStep | null = null;
  if (current !== null && index >= 0) {
    const next = order[index + 1] ?? null;
    currentStep = {
      ...steps[index],
      short: guidedText(current, "short", electric),
      action: {
        label: next
          ? t("dashboard.guided.next", { step: title(next) })
          : t("dashboard.guided.finish"),
        phase: next,
      },
    };
  }
  const action =
    recording && index < 0 && !typedInSpeed
      ? { label: t("dashboard.guided.start"), phase: order[0] }
      : null;
  return {
    mode: recording ? "active" : status.enabled ? "hidden" : "preview",
    hint: t(electric ? "dashboard.guided.hint_ev" : "dashboard.guided.hint"),
    finished,
    steps,
    warmUp: !recording
      ? warmUpText("instruction")
      : action
        ? warmUpText("check")
        : null,
    action,
    current: currentStep,
    disabled: busy,
    typedInNote: typedInSpeed ? t("dashboard.guided.typed_in_note") : null,
  };
}

/**
 * Stopping mid-step ends the guided test with the run, so a tap meant for Next
 * asks first. Without a step in progress, Stop stops straight away.
 */
export function stopConfirmation(model: GuidedTestModel): string | null {
  const step = model.current;
  return step
    ? t("dashboard.guided.confirm_stop", {
        step: step.title,
        label: step.label,
      })
    : null;
}
