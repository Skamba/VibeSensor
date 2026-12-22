import {
  EXPECTED_SCHEMA_VERSION,
  type LiveWsPayload,
} from "../src/contracts/ws_payload_types";
import type { LiveSensor, SensorSpectrum } from "../src/live_store";

/** A live push without sensors or spectra. */
export function makeLivePayload(
  overrides: Partial<LiveWsPayload> = {},
): LiveWsPayload {
  return {
    schema_version: EXPECTED_SCHEMA_VERSION,
    server_time: "2026-01-01T00:00:00Z",
    speed_mps: null,
    sensors: [],
    selected_sensor_id: null,
    rotational_speeds: null,
    ...overrides,
  };
}

/** One connected, unplaced sensor as the live feed delivers it. */
export function makeSensor(
  id: string,
  overrides: Partial<LiveSensor> = {},
): LiveSensor {
  return {
    id,
    name: id,
    connected: true,
    mac_address: id,
    location_code: "",
    last_seen_age_ms: 25,
    dropped_frames: 0,
    frame_loss_recent: false,
    frames_total: 100,
    frame_samples: 200,
    sample_rate_hz: 400,
    firmware_version: "fw-1.0.0",
    firmware_status: "unknown",
    ...overrides,
  };
}

export function makeSpectrum(
  overrides: Partial<SensorSpectrum> = {},
): SensorSpectrum {
  return {
    freq: [10, 15, 20],
    combined: [1, 0.75, 0.5],
    peak_mg: 100,
    strength_metrics: {
      vibration_strength_db: 12,
      peak_amp_g: 1,
      noise_floor_amp_g: 0.1,
      strength_bucket: null,
      top_peaks: [
        { hz: 10, amp: 1, vibration_strength_db: 12, strength_bucket: null },
      ],
    },
    ...overrides,
  };
}
