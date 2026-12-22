import { apiJson, apiUrl } from "./http";
import type {
  DeleteHistoryRunPayload,
  HistoryInsightsResult,
  HistoryListPayload,
} from "./types";

export function historyExportUrl(runId: string): string {
  return apiUrl({
    route: "GET /api/history/{run_id}/export",
    params: { run_id: runId },
  });
}

export function historyReportPdfUrl(runId: string, lang: string): string {
  return apiUrl({
    route: "GET /api/history/{run_id}/report.pdf",
    params: { run_id: runId },
    query: { lang },
  });
}

export async function getHistory(): Promise<HistoryListPayload> {
  return await apiJson<HistoryListPayload>({ route: "GET /api/history" });
}

export async function deleteHistoryRun(
  runId: string,
): Promise<DeleteHistoryRunPayload> {
  return await apiJson<DeleteHistoryRunPayload>({
    route: "DELETE /api/history/{run_id}",
    params: { run_id: runId },
  });
}

export async function getHistoryInsights(
  runId: string,
  lang: string,
): Promise<HistoryInsightsResult> {
  return await apiJson<HistoryInsightsResult>({
    route: "GET /api/history/{run_id}/insights",
    params: { run_id: runId },
    query: { lang },
  });
}
