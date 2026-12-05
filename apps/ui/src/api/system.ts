import { apiJson } from "./http";
import { parseHealthStatusPayload } from "./update_validators";
import type { BrowserClockPayload, HealthStatusPayload } from "./types";

/** Reports the browser clock and zone; the server steps an unsynchronised Pi clock. */
export async function reportBrowserClock(
  epochMs: number,
  timeZone: string | null,
): Promise<BrowserClockPayload> {
  return await apiJson<BrowserClockPayload>({
    route: "POST /api/system/browser-clock",
    json: { epoch_ms: epochMs, time_zone: timeZone },
  });
}

export async function getHealthStatus(): Promise<HealthStatusPayload> {
  return parseHealthStatusPayload(await apiJson({ route: "GET /api/health" }));
}
