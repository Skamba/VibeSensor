import { apiJson } from "./http";
import type {
  EspFlashCancelPayload,
  EspFlashHistoryPayload,
  EspFlashLogsPayload,
  EspFlashPortsPayload,
  EspFlashStartPayload,
  EspFlashStatusPayload,
} from "./types";

const JSON_HEADERS: HeadersInit = { "Content-Type": "application/json" };

export async function getEspFlashPorts(): Promise<EspFlashPortsPayload> {
  return await apiJson<EspFlashPortsPayload>("/api/esp-flash/ports");
}

export async function startEspFlash(
  port: string | null,
  auto_detect: boolean,
): Promise<EspFlashStartPayload> {
  return await apiJson<EspFlashStartPayload>("/api/esp-flash/start", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ port, auto_detect }),
  });
}

export async function getEspFlashStatus(): Promise<EspFlashStatusPayload> {
  return await apiJson<EspFlashStatusPayload>("/api/esp-flash/status");
}

export async function getEspFlashLogs(
  after: number,
): Promise<EspFlashLogsPayload> {
  return await apiJson<EspFlashLogsPayload>(
    `/api/esp-flash/logs?after=${encodeURIComponent(String(after))}`,
  );
}

export async function cancelEspFlash(): Promise<EspFlashCancelPayload> {
  return await apiJson<EspFlashCancelPayload>("/api/esp-flash/cancel", {
    method: "POST",
  });
}

export async function getEspFlashHistory(): Promise<EspFlashHistoryPayload> {
  return await apiJson<EspFlashHistoryPayload>("/api/esp-flash/history");
}
