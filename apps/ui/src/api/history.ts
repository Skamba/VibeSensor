import { apiJson, apiJsonResponse, apiUrl } from "./http";
import type {
  DeleteHistoryRunPayload,
  HistoryInsightsAnalyzingPayload,
  HistoryInsightsPayload,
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
  const response = await apiJsonResponse<HistoryInsightsResult>({
    route: "GET /api/history/{run_id}/insights",
    params: { run_id: runId },
    query: { lang },
  });
  if (typeof response.body === "undefined") {
    throw new Error("Empty history insights response");
  }
  if (response.status === 202) {
    return response.body as HistoryInsightsAnalyzingPayload;
  }
  return response.body as HistoryInsightsPayload;
}
