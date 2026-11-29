import { apiJson } from "./http";
import type {
  ObdPairPayload,
  ObdScanPayload,
  ObdStatusPayload,
  SpeedSourcePayload,
  SpeedSourceRequest,
  SpeedSourceStatusPayload,
} from "./types";

const JSON_HEADERS: HeadersInit = { "Content-Type": "application/json" };
// The server scans for 8 s and may first wait up to 10 s for BlueZ to power the
// adapter on; pairing, trusting and connecting take up to 45 s.
const OBD_SCAN_TIMEOUT_MS = 30_000;
const OBD_PAIR_TIMEOUT_MS = 60_000;

export async function getSettingsSpeedSource(): Promise<SpeedSourcePayload> {
  return await apiJson<SpeedSourcePayload>("/api/settings/speed-source");
}

export async function updateSettingsSpeedSource(
  data: SpeedSourceRequest,
): Promise<SpeedSourcePayload> {
  return await apiJson<SpeedSourcePayload>("/api/settings/speed-source", {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify(data),
  });
}

export async function getSpeedSourceStatus(): Promise<SpeedSourceStatusPayload> {
  return await apiJson<SpeedSourceStatusPayload>(
    "/api/settings/speed-source/status",
  );
}

export async function scanSettingsObdDevices(): Promise<ObdScanPayload> {
  return await apiJson<ObdScanPayload>("/api/settings/obd/scan", {
    method: "POST",
    timeoutMs: OBD_SCAN_TIMEOUT_MS,
  });
}

export async function pairSettingsObdDevice(
  macAddress: string,
): Promise<ObdPairPayload> {
  return await apiJson<ObdPairPayload>("/api/settings/obd/pair", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ mac_address: macAddress }),
    timeoutMs: OBD_PAIR_TIMEOUT_MS,
  });
}

export async function getSettingsObdStatus(): Promise<ObdStatusPayload> {
  return await apiJson<ObdStatusPayload>("/api/settings/obd/status");
}
