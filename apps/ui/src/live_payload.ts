import * as v from "valibot";

import {
  EXPECTED_SCHEMA_VERSION,
  type LiveWsPayload,
} from "./contracts/ws_payload_types";
import type {
  LiveSensor,
  LiveSpectra,
  RotationalSpeeds,
  SensorSpectrum,
} from "./live_store";
import { contractParser } from "./runtime_boundary_validation";

/** Checks a raw push of the live feed and puts it in the page's shape. */

/** One check per array, not a schema per element: spectra are the hot path. */
const finiteNumbers = v.custom<number[]>(
  (input) => Array.isArray(input) && input.every(Number.isFinite),
  "must be an array of finite numbers",
);
const nullableString = v.nullable(v.string());
const nullableNumber = v.nullable(v.number());

const rotationalSpeed = v.object({
  rpm: nullableNumber,
  mode: v.nullable(v.picklist(["calculated", "measured"])),
  reason: v.nullable(
    v.picklist([
      "missing_tire",
      "missing_final_drive",
      "missing_gear_ratio",
      "speed_unavailable",
    ]),
  ),
});

const spectrumSeries = v.object({
  freq: v.optional(finiteNumbers),
  combined_spectrum_amp_g: v.optional(finiteNumbers),
  peak_mg: v.optional(v.number()),
  strength_metrics: v.optional(
    v.object({
      vibration_strength_db: v.number(),
      peak_amp_g: v.number(),
      noise_floor_amp_g: v.number(),
      strength_bucket: nullableString,
      top_peaks: v.array(
        v.object({
          hz: v.number(),
          amp: v.number(),
          vibration_strength_db: v.number(),
          strength_bucket: nullableString,
        }),
      ),
    }),
  ),
});

const parseContract = contractParser<LiveWsPayload>()(
  "websocket payload",
  v.object({
    schema_version: v.string(),
    speed_mps: nullableNumber,
    sensors: v.array(
      v.object({
        id: v.string(),
        mac_address: v.string(),
        name: v.string(),
        connected: v.boolean(),
        location_code: v.string(),
        firmware_version: v.string(),
        firmware_status: v.picklist(["current", "outdated", "unknown"]),
        sample_rate_hz: v.number(),
        last_seen_age_ms: nullableNumber,
        frames_total: v.number(),
        dropped_frames: v.number(),
        frame_loss_recent: v.boolean(),
        frame_samples: v.number(),
      }),
    ),
    rotational_speeds: v.nullable(
      v.object({
        basis_speed_source: nullableString,
        wheel: rotationalSpeed,
        driveshaft: rotationalSpeed,
        engine: rotationalSpeed,
        order_bands: v.nullable(
          v.array(
            v.object({
              key: v.string(),
              code: v.string(),
              center_hz: v.number(),
              tolerance: v.number(),
              firing: v.optional(v.boolean()),
              heard_at: v.optional(v.array(v.string())),
            }),
          ),
        ),
      }),
    ),
    spectra: v.optional(
      v.object({
        frame_fingerprint: v.optional(v.string()),
        freq: v.optional(finiteNumbers),
        sensors: v.optional(v.record(v.string(), spectrumSeries)),
      }),
    ),
  }),
);

export interface LivePayload {
  sensors: LiveSensor[];
  speed_mps: number | null;
  rotational_speeds: RotationalSpeeds | null;
  /** Null for a push without spectra, as most are. */
  spectra: LiveSpectra | null;
}

/** Every complete sensor spectrum, each on its own or the shared frequency axis. */
function liveSpectra(spectra: LiveWsPayload["spectra"]): LiveSpectra | null {
  if (!spectra?.sensors) {
    return null;
  }
  const sensors: Record<string, SensorSpectrum> = {};
  for (const [id, series] of Object.entries(spectra.sensors)) {
    const freq = series.freq?.length ? series.freq : (spectra.freq ?? []);
    const { combined_spectrum_amp_g: combined, strength_metrics } = series;
    if (
      freq.length > 0 &&
      freq.length === combined?.length &&
      strength_metrics &&
      series.peak_mg !== undefined
    ) {
      sensors[id] = {
        freq,
        combined,
        strength_metrics,
        peak_mg: series.peak_mg,
      };
    }
  }
  return { fingerprint: spectra.frame_fingerprint ?? null, sensors };
}

let schemaWarningLogged = false;

/** Throws a `RuntimeBoundaryError` for a payload outside the contract. */
export function parseLivePayload(payload: unknown): LivePayload {
  const { schema_version, spectra, ...live } = parseContract(payload);
  if (schema_version !== EXPECTED_SCHEMA_VERSION && !schemaWarningLogged) {
    schemaWarningLogged = true;
    console.error(
      `[VibeSensor] Unknown WS payload schema_version "${schema_version}" ` +
        `(expected "${EXPECTED_SCHEMA_VERSION}"). The dashboard may not display correctly. ` +
        "Update the UI to match the server version.",
    );
  }
  return { ...live, spectra: liveSpectra(spectra) };
}
