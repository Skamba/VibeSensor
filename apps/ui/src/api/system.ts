import { apiJson } from "./http";
import { parseHealthStatusPayload } from "./update_validators";
import type { BrowserClockPayload, HealthStatusPayload } from "./types";

const JSON_HEADERS: HeadersInit = { "Content-Type": "application/json" };

/** Reports the browser clock and zone; the server steps an unsynchronised Pi clock. */
export async function reportBrowserClock(
  epochMs: number,
  timeZone: string | null,
): Promise<BrowserClockPayload> {
  return await apiJson<BrowserClockPayload>("/api/system/browser-clock", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ epoch_ms: epochMs, time_zone: timeZone }),
  });
}

export async function getHealthStatus(): Promise<HealthStatusPayload> {
  return parseHealthStatusPayload(await apiJson("/api/health"));
}
