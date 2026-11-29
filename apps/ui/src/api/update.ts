import { apiJson } from "./http";
import {
  parseUpdateStatusPayload,
  parseUsbInternetStatusPayload,
} from "./update_validators";
import type {
  UpdateCancelPayload,
  UpdateStartPayload,
  UpdateStartRequestPayload,
  UpdateStatusPayload,
  UsbInternetStatusPayload,
} from "./types";

const JSON_HEADERS: HeadersInit = { "Content-Type": "application/json" };

export async function getUpdateStatus(): Promise<UpdateStatusPayload> {
  return parseUpdateStatusPayload(await apiJson("/api/update/status"));
}

export async function getUpdateInternetStatus(): Promise<UsbInternetStatusPayload> {
  return parseUsbInternetStatusPayload(
    await apiJson("/api/update/internet-status"),
  );
}

export async function startUpdate(
  payload: UpdateStartRequestPayload,
): Promise<UpdateStartPayload> {
  return await apiJson<UpdateStartPayload>("/api/update/start", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
  });
}

export async function cancelUpdate(): Promise<UpdateCancelPayload> {
  return await apiJson<UpdateCancelPayload>("/api/update/cancel", {
    method: "POST",
  });
}
