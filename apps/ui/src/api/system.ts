import * as v from "valibot";

import { contractParser } from "../runtime_boundary_validation";
import { apiJson } from "./http";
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

// Checked for the same reason as the update status (see `update.ts`).
const parseHealthStatus = contractParser<HealthStatusPayload>()(
  "health status response",
  v.object({
    status: v.picklist(["ok", "warn", "degraded"]),
    startup_error: v.nullable(v.string()),
    db_corruption_detected: v.boolean(),
    processing_state: v.string(),
    processing_failures: v.number(),
    degradation_reasons: v.array(v.string()),
    subsystems: v.record(
      v.string(),
      v.object({
        reason_codes: v.array(v.string()),
        status: v.picklist(["ready", "degraded", "unhealthy"]),
      }),
    ),
    data_loss: v.object({
      affected_sensors: v.number(),
      tracked_sensors: v.number(),
      frames_dropped: v.number(),
      queue_overflow_drops: v.number(),
      server_queue_drops: v.number(),
      parse_errors: v.number(),
    }),
    persistence: v.object({
      analysis_active_run_id: v.nullable(v.string()),
      analysis_elapsed_s: v.nullable(v.number()),
      analysis_in_progress: v.boolean(),
      analysis_queue_depth: v.number(),
      analysis_started_at: v.nullable(v.number()),
      write_error: v.nullable(v.string()),
    }),
    root_side: v.object({
      state: v.picklist(["current", "outdated", "not_installed"]),
    }),
  }),
);

export async function getHealthStatus(): Promise<HealthStatusPayload> {
  return parseHealthStatus(await apiJson({ route: "GET /api/health" }));
}
