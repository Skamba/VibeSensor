import type { RecordingStatusPayload } from "../../api/types";
import {
  CAPABILITY_FAMILIES,
  type Capabilities,
  type CapabilityFamily,
  type CapabilityMark,
  capabilityFamilyKey,
  capabilityMark,
  capabilityNoteKey,
  type FuelType,
} from "../../capabilities";
import { fmt, formatInt, formatSpeed } from "../../format";
import { t } from "../../i18n";

/** Text for the server's capture-readiness checks. */

export type Readiness = NonNullable<
  RecordingStatusPayload["capture_readiness"]
>;
export type ReadinessCheck = Readiness["checks"][number];
/** The server's reason codes (`ReadinessReason` in `domain/capture_readiness.py`). */
export type ReadinessReason = NonNullable<ReadinessCheck["reason_key"]>;
type ReadinessCheckKey = ReadinessCheck["check_key"];

/** The page a button on Live opens; `open-add-car` also opens the car wizard. */
export type LiveAction =
  | "open-history"
  | "open-cars"
  | "open-add-car"
  | "open-sensors"
  | "open-speed-source";

export interface ActionButton {
  action: LiveAction;
  label: string;
}

export interface ChecklistItem {
  checkKey: ReadinessCheckKey;
  state: ReadinessCheck["state"];
  label: string;
  stateText: string;
  detail: string;
}

const CHECK_ORDER = [
  "sensors_ready",
  "reference_ready",
  "speed_stable",
] as const satisfies readonly ReadinessCheckKey[];

/** Reason keys each check has its own message for; anything else reads as ready. */
const KNOWN_REASONS: Record<ReadinessCheckKey, readonly ReadinessReason[]> = {
  sensors_ready: [
    "no_live_sensors",
    "sensor_locations_missing",
    "frame_loss_high",
    "recent_frame_loss",
    "sensor_timing_unreliable",
    "limited_sensor_coverage",
  ],
  reference_ready: [
    "active_car_missing",
    "speed_source_not_live",
    "speed_source_fallback_active",
    "speed_sample_stale",
    "speed_sample_missing",
    "obd_rpm_missing",
    "obd_rpm_stale",
  ],
  speed_stable: [
    "speed_sample_missing",
    "speed_too_low",
    "speed_stabilizing",
    "speed_variation_high",
  ],
  capture_ready: ["capture_blocked", "ready_with_warnings"],
};

export function findCheck(
  readiness: Readiness | null,
  checkKey: ReadinessCheckKey,
): ReadinessCheck | null {
  return (
    readiness?.checks.find((check) => check.check_key === checkKey) ?? null
  );
}

function detailNumber(
  check: ReadinessCheck,
  key: string,
  fallback = 0,
): number {
  const value = check.details?.[key];
  return typeof value === "number" ? value : fallback;
}

export function detailCount(
  check: ReadinessCheck,
  key: string,
  fallback = 0,
): number {
  return Math.max(0, Math.ceil(detailNumber(check, key, fallback)));
}

export function checkDetail(check: ReadinessCheck): string {
  const key = check.check_key;
  const group = key in KNOWN_REASONS ? key : "capture_ready";
  const reasonKey = check.reason_key ?? null;
  const reason =
    reasonKey !== null && KNOWN_REASONS[group].includes(reasonKey)
      ? reasonKey
      : "ready";
  let vars: Record<string, string | number> | undefined;
  if (key === "sensors_ready") {
    if (reason === "sensor_locations_missing") {
      vars = {
        count: detailCount(check, "unassigned_sensor_count"),
      };
    } else if (reason === "sensor_timing_unreliable") {
      vars = {
        count: detailCount(check, "timing_unreliable_sensor_count"),
      };
    } else if (reason === "frame_loss_high" || reason === "recent_frame_loss") {
      vars = { percent: fmt(detailNumber(check, "frame_loss_pct"), 1) };
    } else if (reason !== "no_live_sensors") {
      vars = { count: detailCount(check, "live_sensor_count") };
    }
  } else if (key === "speed_stable") {
    if (reason === "speed_too_low") {
      vars = {
        minimumSpeed: formatSpeed(
          detailCount(check, "minimum_speed_kmh", 20),
          0,
        ),
      };
    } else if (reason === "speed_stabilizing") {
      vars = { seconds: formatInt(detailCount(check, "dwell_remaining_s")) };
    }
  }
  return t(`dashboard.capture_readiness.${group}.${reason}`, vars);
}

/** The first check in *state*; `capture_ready` only repeats the others. */
export function leadingCheck(
  readiness: Readiness,
  state: ReadinessCheck["state"],
): ReadinessCheck | null {
  return (
    readiness.checks.find(
      (check) => check.state === state && check.check_key !== "capture_ready",
    ) ?? null
  );
}

/** The most relevant problem (or warning, when ready) as one sentence. */
export function readinessSummary(readiness: Readiness | null): string {
  if (!readiness) {
    return "";
  }
  const check = readiness.is_ready
    ? leadingCheck(readiness, "warn")
    : (leadingCheck(readiness, "fail") ??
      findCheck(readiness, "capture_ready"));
  return check ? checkDetail(check) : "";
}

/** Checks to list; while setting up only the ones still failing. */
export function checklist(
  readiness: Readiness | null,
  setupMode: boolean,
): ChecklistItem[] {
  return CHECK_ORDER.map((key) => findCheck(readiness, key))
    .filter(
      (check): check is ReadinessCheck =>
        check !== null && (!setupMode || check.state !== "pass"),
    )
    .map((check) => ({
      checkKey: check.check_key,
      state: check.state,
      label: t(`dashboard.capture_readiness.${check.check_key}.label`),
      // A steady speed is advice for the guided hold step; it never blocks.
      stateText: t(
        `dashboard.capture_readiness.state.${
          check.check_key === "speed_stable" && check.state === "warn"
            ? "advice"
            : check.state
        }`,
      ),
      detail: checkDetail(check),
    }));
}

// --- "This run can test" -------------------------------------------------------

interface CapabilityItem {
  family: CapabilityFamily;
  label: string;
  mark: CapabilityMark;
  note: string | null;
  /** Where the driver can fix it. */
  fix: ActionButton | null;
}

export interface CapabilityModel {
  items: CapabilityItem[];
  /** The typed-in speed caveat (chosen, or standing in for a lost live source); fixed on the speed-source tab. */
  manualNote: string | null;
}

const CAPABILITY_FIX: Record<string, LiveAction> = {
  missing_tire: "open-cars",
  missing_final_drive: "open-cars",
  estimated_final_drive: "open-cars",
  estimated_ratios: "open-cars",
  missing_top_gear: "open-cars",
  missing_ratios: "open-cars",
  estimated_top_gear: "open-speed-source",
  hybrid_estimated: "open-speed-source",
};

/**
 * What the run can test with the active car's references and the speed
 * source (docs/user_journeys.md §5.1). Never blocks the start. An EV's
 * driveline is named its motor (§5.3).
 */
export function capabilityModel(
  capabilities: Capabilities | null,
  fuelType: FuelType,
  manualSpeedText: string,
  fallbackReason: string | null,
): CapabilityModel | null {
  if (!capabilities) {
    return null;
  }
  const items = CAPABILITY_FAMILIES.map((family): CapabilityItem => {
    const value = capabilities[family];
    const fix = CAPABILITY_FIX[value];
    const noteKey = capabilityNoteKey(family, value);
    return {
      family,
      label: t(capabilityFamilyKey(family, fuelType)),
      mark: capabilityMark(value),
      note: noteKey ? t(noteKey) : null,
      fix: fix
        ? {
            action: fix,
            label: t(`dashboard.capabilities.fix.${family}.${value}`),
          }
        : null,
    };
  });
  return {
    items,
    manualNote: CAPABILITY_FAMILIES.some(
      (family) => capabilities[family] === "manual_speed",
    )
      ? fallbackReason
        ? t("dashboard.capabilities.fallback_note", {
            reason: fallbackReason,
            speed: manualSpeedText,
          })
        : t("dashboard.capabilities.manual_note", { speed: manualSpeedText })
      : null,
  };
}
