import {
  EXPECTED_SCHEMA_VERSION,
  type LiveWsPayload,
  type WsErrorPayload,
} from "./contracts/ws_payload_types";
import type {
  AdaptedSensor,
  AdaptedPayload,
  SpectrumSensorData,
  SpectrumFrameData,
} from "./transport/live_models";
import { uiLogger } from "./ui_logger";
import { validateLiveWsPayload } from "./ws_payload_validator";

function hasCompleteSpectrumData(
  freq: number[],
  combined: number[],
  strengthMetrics: SpectrumSensorData["strength_metrics"] | null,
): strengthMetrics is NonNullable<SpectrumSensorData["strength_metrics"]> {
  return (
    freq.length > 0 &&
    combined.length > 0 &&
    strengthMetrics !== null &&
    freq.length === combined.length
  );
}

function adaptSpectra(
  spectra: LiveWsPayload["spectra"],
): AdaptedPayload["spectra"] | null {
  if (!spectra?.sensors) return null;
  const sharedFreq = spectra.freq ?? [];

  const adaptedSensors: Record<string, SpectrumSensorData> = {};
  for (const [sensorId, spectrum] of Object.entries(spectra.sensors)) {
    const rawPerSensorFreq = spectrum.freq ?? [];
    const freq = rawPerSensorFreq.length > 0 ? rawPerSensorFreq : sharedFreq;
    const combined = spectrum.combined_spectrum_amp_g ?? [];
    const strengthMetrics = spectrum.strength_metrics ?? null;
    const peakMg = spectrum.peak_mg;
    if (
      !hasCompleteSpectrumData(freq, combined, strengthMetrics) ||
      peakMg === undefined
    ) {
      continue;
    }
    adaptedSensors[sensorId] = {
      freq,
      combined,
      strength_metrics: strengthMetrics,
      peak_mg: peakMg,
    };
  }

  const adaptedSpectra: SpectrumFrameData = {
    sensors: adaptedSensors,
  };
  if (typeof spectra.frame_fingerprint === "string") {
    adaptedSpectra.frame_fingerprint = spectra.frame_fingerprint;
  }
  return adaptedSpectra;
}

let schemaWarningLogged = false;

function warnOnUnknownSchemaVersion(schemaVersion: string): void {
  if (schemaVersion !== EXPECTED_SCHEMA_VERSION && !schemaWarningLogged) {
    schemaWarningLogged = true;
    uiLogger.error(
      `[VibeSensor] Unknown WS payload schema_version "${schemaVersion}" ` +
        `(expected "${EXPECTED_SCHEMA_VERSION}"). The dashboard may not display correctly. ` +
        "Update the UI to match the server version.",
    );
  }
}

/** The server sent its error frame in place of a payload it failed to build. */
export class ServerPayloadBuildError extends Error {
  readonly code: WsErrorPayload["error"];

  constructor(code: WsErrorPayload["error"]) {
    super(`The server could not build the live payload (${code}).`);
    this.name = "ServerPayloadBuildError";
    this.code = code;
  }
}

const WS_ERROR_CODES: ReadonlySet<string> = new Set<WsErrorPayload["error"]>([
  "payload_build_failed",
] satisfies WsErrorPayload["error"][]);

function isWsErrorPayload(payload: object): payload is WsErrorPayload {
  const code: unknown = (payload as { error?: unknown }).error;
  return typeof code === "string" && WS_ERROR_CODES.has(code);
}

export function adaptServerPayload(payload: unknown): AdaptedPayload {
  if (payload === null || typeof payload !== "object") {
    throw new Error("Missing websocket payload.");
  }
  if (isWsErrorPayload(payload)) {
    throw new ServerPayloadBuildError(payload.error);
  }

  const validatedPayload = validateLiveWsPayload(payload);
  warnOnUnknownSchemaVersion(validatedPayload.schema_version);

  return {
    sensors: validatedPayload.sensors as AdaptedSensor[],
    speed_mps: validatedPayload.speed_mps,
    rotational_speeds: validatedPayload.rotational_speeds
      ? validatedPayload.rotational_speeds
      : null,
    spectra: adaptSpectra(validatedPayload.spectra),
  };
}
