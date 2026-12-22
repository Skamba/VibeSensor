import type { RecordingStatusPayload } from "../../api/types";
import type { Feedback } from "../../components/feedback";
import type { Variant } from "../../components/maintenance";
import { formatInt } from "../../format";
import { t } from "../../i18n";
import type { KeepAwakeMode } from "../../keep_awake";
import type { CarSelectionState } from "../../settings_store";
import {
  type ActionButton,
  type ChecklistItem,
  checkDetail,
  checklist,
  detailCount,
  findCheck,
  type LiveAction,
  leadingCheck,
  type Readiness,
  type ReadinessCheck,
  readinessSummary,
} from "./readiness";

/** Pure view models for recording on Live: the first-run setup, the recording card and the action bar. */

export type PendingAction = "starting" | "stopping" | null;
export type LoggingError = { kind: "error" | "unavailable"; message: string };
interface SummaryPanel {
  title: string;
  body: string;
  detail: string | null;
  action: ActionButton | null;
}

/** Where recording stands; every part of Live that depends on it reads this. */
type RecordingPhase =
  | "unavailable"
  | "starting"
  | "recording"
  | "stopping"
  | "analyzing"
  | "saved"
  | "idle";

function recordingPhase(
  status: RecordingStatusPayload,
  pending: PendingAction,
): RecordingPhase {
  if (pending !== null) {
    return pending;
  }
  if (status.enabled) {
    return "recording";
  }
  if (status.analysis_in_progress) {
    return "analyzing";
  }
  return status.last_completed_run_id ? "saved" : "idle";
}

export interface RecordingModel {
  phase: RecordingPhase;
  /** What went wrong: a failed start or stop, or a write error. */
  failure: string | null;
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
  startDisabled: boolean;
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
  return recordingPhase(status, null) === "idle";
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
  const action = (target: LiveAction, key: string) => ({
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
  startDisabled: true,
  setupMode: false,
};

/** The recording card for the current server status and pending action. */
export function recordingModel(input: RecordingInputs): RecordingModel {
  const { status, pending, elapsedText } = input;
  const readiness = status.capture_readiness ?? null;
  const phase = recordingPhase(status, pending);
  const base = {
    ...EMPTY_RECORDING,
    phase,
    failure: status.write_error || null,
    runIdText: runIdText(status),
    samplesText: formatInt(status.raw_samples_written ?? 0),
  };
  const state = (pillVariant: Variant, key: string) => {
    const text = t(`dashboard.recording_phase.${key}`);
    return { pillVariant, pillText: text, phaseText: text };
  };
  if (phase === "starting") {
    return {
      ...base,
      ...state("muted", "starting"),
      showPill: true,
      summaryText: t("dashboard.logging.starting"),
    };
  }
  if (phase === "stopping") {
    return {
      ...base,
      ...state("warn", "stopping"),
      showPill: true,
      summaryText: t("dashboard.logging.stopping"),
      elapsedText,
    };
  }
  if (phase === "recording") {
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
    };
  }
  const blocked = blockingCheck(readiness);
  // The checks see only that the speed is missing; the hint says why.
  const speedHint =
    blocked?.check_key === "reference_ready" &&
    blocked.reason_key !== "active_car_missing"
      ? input.speedHint
      : null;
  if (phase !== "idle") {
    const analyzing = phase === "analyzing";
    const key = analyzing ? "processing" : "saved";
    const text = `dashboard.logging.${key}`;
    return {
      ...base,
      ...state(analyzing ? "warn" : "ok", key),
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
      phase: "unavailable",
      failure: model.failure,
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
    failure: message,
    pillVariant: "bad",
    pillText: message,
    showPill: true,
    summaryText: message,
    summaryPanel: null,
  };
}

interface SetupStep {
  key: "car" | "speed" | "sensors";
  /** `current` is the first step still to do; later ones are `todo`. */
  state: "done" | "current" | "todo";
  title: string;
  status: string;
  action: ActionButton | null;
}

export interface SetupModel {
  steps: SetupStep[];
  /** The first step still to do. */
  next: SetupStep;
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
 * known, and once all three are done.
 */
export function setupModel(input: SetupInputs): SetupModel | null {
  const { carSelection, readiness } = input;
  if (carSelection.kind === "loading" || readiness === null) {
    return null;
  }
  const action = (
    target: LiveAction,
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
  if (firstOpen < 0) {
    return null;
  }
  const steps = [car, speed, sensors].map(
    (step, index): SetupStep => ({
      key: step.key,
      state: step.done ? "done" : index === firstOpen ? "current" : "todo",
      title: t(`dashboard.setup.${step.key}.title`),
      status: step.status,
      action: step.done ? null : step.action,
    }),
  );
  return { steps, next: steps[firstOpen] };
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
  recording: RecordingModel;
  setup: SetupModel | null;
  /** The server has said whether a run can start. */
  readinessKnown: boolean;
}): ActionBarModel {
  const { recording, setup } = input;
  const { phase, failure } = recording;
  const start = (disabled: boolean): ActionBarButton => ({
    kind: "start",
    label: t("dashboard.start_recording"),
    disabled,
  });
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
  switch (phase) {
    case "unavailable":
      return bar(phase, t("status.unavailable"), start(true));
    case "starting":
      return bar(phase, t("dashboard.bar.starting"), start(true));
    case "recording":
    case "stopping":
      return bar(
        phase,
        t(`dashboard.bar.${phase}`),
        {
          kind: "stop",
          label: t("dashboard.stop_recording"),
          disabled: phase === "stopping",
        },
        { elapsed: recording.elapsedText },
      );
    case "analyzing":
    case "saved":
      return bar(
        "after",
        t(`dashboard.bar.${phase}`),
        {
          kind: "open",
          action: "open-history",
          label: t("dashboard.logging.saved.action"),
        },
        { secondary: start(recording.startDisabled) },
      );
  }
  if (setup?.next.action) {
    const { next, steps } = setup;
    return bar(
      "setup",
      t("dashboard.bar.setup_step", {
        n: steps.indexOf(next) + 1,
        total: steps.length,
        step: next.title,
      }),
      { kind: "open", ...setup.next.action },
    );
  }
  if (!input.readinessKnown) {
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
