import { apiJson } from "./http";
import type * as Local from "../api/types";
import type * as Transport from "./types";

const JSON_HEADERS: HeadersInit = { "Content-Type": "application/json" };

export async function getSensorLocations(): Promise<Local.SensorLocationsResponse> {
  return await apiJson<Transport.SensorLocationsResponse>(
    "/api/sensor-locations",
  );
}

export async function setSensorLocation(
  sensorId: string,
  locationCode: string,
): Promise<void> {
  await apiJson(`/api/sensors/${encodeURIComponent(sensorId)}/location`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ location_code: locationCode }),
  });
}

export async function identifySensor(
  sensorId: string,
  durationMs = 1500,
): Promise<void> {
  await apiJson(`/api/sensors/${encodeURIComponent(sensorId)}/identify`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ duration_ms: durationMs }),
  });
}

export async function removeSensor(sensorId: string): Promise<void> {
  await apiJson(`/api/sensors/${encodeURIComponent(sensorId)}`, {
    method: "DELETE",
  });
}
