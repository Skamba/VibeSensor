import type { FuelType } from "./capabilities";
import { defaultLocationCodes } from "./constants";
import { t } from "./i18n";
import type { LiveSensor } from "./live_store";

/** Where a sensor is, what it is called, and what a set of locations can tell. */

const KNOWN_CODES: ReadonlySet<string> = new Set(defaultLocationCodes);

/**
 * A location as a run stores it (a code like "engine_bay" or the server's
 * English label "Engine Bay") in the UI language; unknown text passes through.
 * Alternatives the server joins with " / " (a spread-out origin) are each
 * translated.
 */
export function locationLabel(location: string): string {
  const parts = location.split(" / ");
  if (parts.length > 1) {
    return parts.map((part) => locationLabel(part)).join(" / ");
  }
  const code = location
    .trim()
    .toLowerCase()
    .replace(/[\s-]+/g, "_");
  return KNOWN_CODES.has(code) ? t(`location.${code}`) : location;
}

/**
 * The location the sensor is assigned to, or "" while it is unplaced. Only the
 * assignment counts: a sensor named "front-left" is not at a wheel until the
 * owner places it there, which is also how the server's readiness counts it.
 */
export function assignedLocation(
  sensor: LiveSensor,
  codes: readonly string[],
): string {
  const code = String(sensor.location_code || "").trim();
  return codes.includes(code) ? code : "";
}

/**
 * How Live names a sensor: its location once placed, else its own name with
 * an "unplaced" marker, so a name like "front-left" never reads as a location.
 */
export function sensorLabel(sensor: LiveSensor, code: string): string {
  if (code) {
    return t(`location.${code}`);
  }
  return t("sensors.unplaced_name", {
    name: String(sensor.name || sensor.id).trim(),
  });
}

/**
 * The sensors that hear a band's order, named, strongest first; null where
 * none does. The server judges it by the report's rule over the last few
 * seconds (`heard_at`); a sensor the page does not know is left out.
 */
export function heardAtText(
  heardAt: readonly string[] | undefined,
  sensorName: (sensorId: string) => string | null,
): string | null {
  const names = (heardAt ?? [])
    .map(sensorName)
    .filter((name): name is string => Boolean(name));
  return names.length ? names.join(", ") : null;
}

type SensorLayoutKind =
  | "single"
  | "no_wheels"
  | "one_wheel"
  | "some_wheels"
  | "four_wheels";

const WHEEL_CODES: ReadonlySet<string> = new Set(
  defaultLocationCodes.filter((code) => code.endsWith("_wheel")),
);

/** What a set of sensor locations can localise (docs/user_journeys.md §5.2). */
export interface SensorLayout {
  kind: SensorLayoutKind;
  wheelCount: number;
}

/** The layout of the sensors that have a location, or `null` when none has. */
export function sensorLayout(
  locationCodes: readonly string[],
): SensorLayout | null {
  const located = locationCodes.filter((code) => code !== "");
  if (located.length === 0) {
    return null;
  }
  const wheelCount = new Set(located.filter((code) => WHEEL_CODES.has(code)))
    .size;
  const kind: SensorLayoutKind =
    located.length === 1
      ? "single"
      : wheelCount === WHEEL_CODES.size
        ? "four_wheels"
        : wheelCount > 1
          ? "some_wheels"
          : wheelCount === 1
            ? "one_wheel"
            : "no_wheels";
  return { kind, wheelCount };
}

/** One sentence on what the layout can and cannot tell; an EV has no engine. */
export function layoutConsequence(
  layout: SensorLayout,
  fuelType: FuelType,
): string {
  const ev = layout.kind === "single" && fuelType === "EV" ? "_ev" : "";
  return t(`sensors.layout.${layout.kind}${ev}`, {
    count: layout.wheelCount,
    total: WHEEL_CODES.size,
  });
}
