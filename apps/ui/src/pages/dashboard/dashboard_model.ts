import type { RecordingStatusPayload } from "../../api/types";
import type { Variant } from "../../components/maintenance";
import { nearTieDominanceThreshold } from "../../constants";
import {
  fmt,
  formatInt,
  formatMg,
  kmhInUnit,
  speedUnitText,
} from "../../format";
import { t } from "../../i18n";
import type {
  LiveSensor,
  LiveSpectra,
  RotationalSpeeds,
} from "../../live_store";
import { heardAtText } from "../../sensor_locations";
import type { CarSelectionState } from "../../settings_store";
import {
  findCheck,
  type Readiness,
  type ReadinessReason,
  readinessSummary,
} from "./readiness";

/** Pure text for the Live overview: run health, freshness, strongest signal, speed. */

interface LiveHealth {
  variant: Variant;
  text: string;
  summary: string;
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

/** The strongest signal: one sensor that stands out, else how many are about equal. */
export function strongestText(
  strongest: StrongestSignal | null,
  label: (sensor: LiveSensor) => string,
): string {
  if (!strongest) {
    return t("dashboard.strongest_signal_none");
  }
  const level = {
    mg: formatMg(strongest.mg),
    value: formatInt(strongest.db),
  };
  return strongest.sensor
    ? t("dashboard.strongest_signal_value", {
        sensor: label(strongest.sensor),
        ...level,
      })
    : t("dashboard.strongest_signal_tie", {
        count: formatInt(strongest.tied),
        ...level,
      });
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
