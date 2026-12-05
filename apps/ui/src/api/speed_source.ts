import { apiJson } from "./http";
import type {
  ObdPairPayload,
  ObdScanPayload,
  ObdStatusPayload,
  SpeedSourcePayload,
  SpeedSourceRequest,
  SpeedSourceStatusPayload,
} from "./types";

// The server scans for 8 s and may first wait up to 10 s for BlueZ to power the
// adapter on; pairing, trusting and connecting take up to 45 s.
const OBD_SCAN_TIMEOUT_MS = 30_000;
const OBD_PAIR_TIMEOUT_MS = 60_000;

export async function getSettingsSpeedSource(): Promise<SpeedSourcePayload> {
  return await apiJson<SpeedSourcePayload>({
    route: "GET /api/settings/speed-source",
  });
}

export async function updateSettingsSpeedSource(
  data: SpeedSourceRequest,
): Promise<SpeedSourcePayload> {
  return await apiJson<SpeedSourcePayload>({
    route: "PUT /api/settings/speed-source",
    json: data,
  });
}

export async function getSpeedSourceStatus(): Promise<SpeedSourceStatusPayload> {
  return await apiJson<SpeedSourceStatusPayload>({
    route: "GET /api/settings/speed-source/status",
  });
}

export async function scanSettingsObdDevices(): Promise<ObdScanPayload> {
  return await apiJson<ObdScanPayload>({
    route: "POST /api/settings/obd/scan",
    timeoutMs: OBD_SCAN_TIMEOUT_MS,
  });
}

export async function pairSettingsObdDevice(
  macAddress: string,
): Promise<ObdPairPayload> {
  return await apiJson<ObdPairPayload>({
    route: "POST /api/settings/obd/pair",
    json: { mac_address: macAddress },
    timeoutMs: OBD_PAIR_TIMEOUT_MS,
  });
}

export async function getSettingsObdStatus(): Promise<ObdStatusPayload> {
  return await apiJson<ObdStatusPayload>({
    route: "GET /api/settings/obd/status",
  });
}
