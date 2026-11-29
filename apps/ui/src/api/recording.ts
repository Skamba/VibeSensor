import { apiJson } from "./http";
import type { GuidedPhase, RecordingStatusPayload } from "./types";

const JSON_HEADERS: HeadersInit = { "Content-Type": "application/json" };

export async function getRecordingStatus(): Promise<RecordingStatusPayload> {
  return await apiJson<RecordingStatusPayload>("/api/recording/status");
}

export async function startRecordingRun(): Promise<RecordingStatusPayload> {
  return await apiJson<RecordingStatusPayload>("/api/recording/start", {
    method: "POST",
  });
}

export async function stopRecordingRun(): Promise<RecordingStatusPayload> {
  return await apiJson<RecordingStatusPayload>("/api/recording/stop", {
    method: "POST",
  });
}

/** Marks the guided test-drive step the driver starts now; `null` ends the guided test. */
export async function markGuidedPhase(
  phase: GuidedPhase | null,
): Promise<RecordingStatusPayload> {
  return await apiJson<RecordingStatusPayload>("/api/recording/guided-phase", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ phase }),
  });
}
