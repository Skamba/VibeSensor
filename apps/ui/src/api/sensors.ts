import { apiJson } from "./http";
import type { SensorLocationsResponse } from "./types";

export async function getSensorLocations(): Promise<SensorLocationsResponse> {
  return await apiJson<SensorLocationsResponse>({
    route: "GET /api/sensor-locations",
  });
}

export async function setSensorLocation(
  sensorId: string,
  locationCode: string,
): Promise<void> {
  await apiJson({
    route: "POST /api/sensors/{sensor_id}/location",
    params: { sensor_id: sensorId },
    json: { location_code: locationCode },
  });
}

export async function identifySensor(
  sensorId: string,
  durationMs = 1500,
): Promise<void> {
  await apiJson({
    route: "POST /api/sensors/{sensor_id}/identify",
    params: { sensor_id: sensorId },
    json: { duration_ms: durationMs },
  });
}

export async function removeSensor(sensorId: string): Promise<void> {
  await apiJson({
    route: "DELETE /api/sensors/{sensor_id}",
    params: { sensor_id: sensorId },
  });
}
