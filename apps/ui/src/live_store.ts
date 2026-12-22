import { computed, signal } from "@preact/signals";

import { getSensorLocations } from "./api/sensors";
import { defaultLocationCodes } from "./constants";
import type {
  StrengthMetricsPayload,
  WsRotationalSpeeds,
  WsSensorInfo,
} from "./contracts/ws_payload_types";
import { sensorLayout } from "./sensor_layout";
import { t } from "./i18n";
import { assignedLocation, sensorLabel } from "./sensor_locations";
import type { WsUiState } from "./ws";

/** Live data shared by the dashboard, sensors, and spectrum pages. */

export type LiveSensor = WsSensorInfo;
export type RotationalSpeeds = WsRotationalSpeeds;

export interface SensorSpectrum {
  freq: number[];
  /** Amplitude in g per frequency. */
  combined: number[];
  /** The dominant peak in mg on the report's scale (a tone's peak, the axes as a vector). */
  peak_mg: number;
  strength_metrics: StrengthMetricsPayload;
}

export interface LiveSpectra {
  /** Identifies the frame, so an unchanged one is not drawn again. */
  fingerprint: string | null;
  /** By sensor id. */
  sensors: Record<string, SensorSpectrum>;
}

export const sensors = signal<LiveSensor[]>([]);
export const selectedSensorId = signal<string | null>(null);
export const speedMps = signal<number | null>(null);
export const rotationalSpeeds = signal<RotationalSpeeds | null>(null);
export const spectra = signal<LiveSpectra>({
  fingerprint: null,
  sensors: {},
});

/** Link to the server's live feed (also set by demo mode). */
export const wsState = signal<WsUiState>("connecting");
/**
 * Why the last live frame carried no usable data, until a valid one arrives:
 * the server reported it could not build the payload, or the UI rejected it.
 */
export interface LivePayloadProblem {
  kind: "server_build_failed" | "invalid_payload";
  /** Technical English for the log, not for display. */
  detail: string;
}
export const payloadError = signal<LivePayloadProblem | null>(null);
export const hasReceivedPayload = signal(false);

/** Location codes a sensor can be assigned to. */
const locationCodes = signal<string[]>(defaultLocationCodes.slice());

/** Bumped when a recording starts, stops, or finishes, so History reloads. */
export const runsChanged = signal(0);

/** The sensor's assigned location code, or "" while it is unplaced. */
export function locationOf(sensor: LiveSensor): string {
  return assignedLocation(sensor, locationCodes.value);
}

/** How Live names a sensor (see `sensorLabel`). */
export function labelOf(sensor: LiveSensor): string {
  return sensorLabel(sensor, locationOf(sensor), t);
}

/** The layout of the connected sensors that have a location. */
export const liveSensorLayout = computed(() =>
  sensorLayout(
    sensors.value.filter((sensor) => sensor.connected).map(locationOf),
  ),
);

export async function loadLocationCodes(): Promise<void> {
  const { locations } = await getSensorLocations();
  const codes = Array.isArray(locations)
    ? locations
        .map((row) => row.code)
        .filter((code): code is string => typeof code === "string")
    : [];
  locationCodes.value = codes.length ? codes : defaultLocationCodes.slice();
}

/** Keeps the selected sensor valid: first connected one, else the first. */
export function syncSelection(): void {
  const list = sensors.value;
  const current = selectedSensorId.value;
  if (current && list.some((sensor) => sensor.id === current)) {
    return;
  }
  const fallback = list.find((sensor) => sensor.connected) ?? list[0];
  selectedSensorId.value = fallback?.id ?? null;
}
