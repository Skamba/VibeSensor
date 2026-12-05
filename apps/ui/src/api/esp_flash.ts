import { apiJson } from "./http";
import type {
  EspFlashCancelPayload,
  EspFlashHistoryPayload,
  EspFlashLogsPayload,
  EspFlashPortsPayload,
  EspFlashStartPayload,
  EspFlashStatusPayload,
} from "./types";

export async function getEspFlashPorts(): Promise<EspFlashPortsPayload> {
  return await apiJson<EspFlashPortsPayload>({
    route: "GET /api/esp-flash/ports",
  });
}

export async function startEspFlash(
  port: string | null,
  auto_detect: boolean,
): Promise<EspFlashStartPayload> {
  return await apiJson<EspFlashStartPayload>({
    route: "POST /api/esp-flash/start",
    json: { port, auto_detect },
  });
}

export async function getEspFlashStatus(): Promise<EspFlashStatusPayload> {
  return await apiJson<EspFlashStatusPayload>({
    route: "GET /api/esp-flash/status",
  });
}

export async function getEspFlashLogs(
  after: number,
): Promise<EspFlashLogsPayload> {
  return await apiJson<EspFlashLogsPayload>({
    route: "GET /api/esp-flash/logs",
    query: { after },
  });
}

export async function cancelEspFlash(): Promise<EspFlashCancelPayload> {
  return await apiJson<EspFlashCancelPayload>({
    route: "POST /api/esp-flash/cancel",
  });
}

export async function getEspFlashHistory(): Promise<EspFlashHistoryPayload> {
  return await apiJson<EspFlashHistoryPayload>({
    route: "GET /api/esp-flash/history",
  });
}
