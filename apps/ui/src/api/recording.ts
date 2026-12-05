import { apiJson } from "./http";
import type { GuidedPhase, RecordingStatusPayload } from "./types";

export async function getRecordingStatus(): Promise<RecordingStatusPayload> {
  return await apiJson<RecordingStatusPayload>({
    route: "GET /api/recording/status",
  });
}

export async function startRecordingRun(): Promise<RecordingStatusPayload> {
  return await apiJson<RecordingStatusPayload>({
    route: "POST /api/recording/start",
  });
}

export async function stopRecordingRun(): Promise<RecordingStatusPayload> {
  return await apiJson<RecordingStatusPayload>({
    route: "POST /api/recording/stop",
  });
}

/** Marks the guided test-drive step the driver starts now; `null` ends the guided test. */
export async function markGuidedPhase(
  phase: GuidedPhase | null,
): Promise<RecordingStatusPayload> {
  return await apiJson<RecordingStatusPayload>({
    route: "POST /api/recording/guided-phase",
    json: { phase },
  });
}
