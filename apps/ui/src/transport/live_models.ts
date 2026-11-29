import {
  EXPECTED_SCHEMA_VERSION,
  type StrengthMetricsPayload,
  type WsSensorInfo,
  type WsRotationalSpeeds,
} from "../contracts/ws_payload_types";

export const EXPECTED_LIVE_PAYLOAD_SCHEMA_VERSION = EXPECTED_SCHEMA_VERSION;

export type StrengthMetrics = StrengthMetricsPayload;

export interface SpectrumSensorData {
  freq: number[];
  strength_metrics: StrengthMetrics;
  /** The dominant peak in mg on the report's scale (a tone's peak, the axes as a vector). */
  peak_mg: number;
  combined: number[];
}

export interface SpectrumFrameData {
  frame_fingerprint?: string | null;
  sensors: Record<string, SpectrumSensorData>;
}

export type AdaptedSensor = Pick<
  WsSensorInfo,
  | "id"
  | "name"
  | "connected"
  | "mac_address"
  | "location_code"
  | "last_seen_age_ms"
  | "dropped_frames"
  | "frame_loss_recent"
  | "frames_total"
  | "frame_samples"
  | "sample_rate_hz"
  | "firmware_version"
  | "firmware_status"
>;

export type RotationalSpeeds = WsRotationalSpeeds;

export interface AdaptedPayload {
  sensors: AdaptedSensor[];
  speed_mps: number | null;
  rotational_speeds: RotationalSpeeds | null;
  spectra: SpectrumFrameData | null;
}
