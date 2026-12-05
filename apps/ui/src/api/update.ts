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

export async function getUpdateStatus(): Promise<UpdateStatusPayload> {
  return parseUpdateStatusPayload(
    await apiJson({ route: "GET /api/update/status" }),
  );
}

export async function getUpdateInternetStatus(): Promise<UsbInternetStatusPayload> {
  return parseUsbInternetStatusPayload(
    await apiJson({ route: "GET /api/update/internet-status" }),
  );
}

export async function startUpdate(
  payload: UpdateStartRequestPayload,
): Promise<UpdateStartPayload> {
  return await apiJson<UpdateStartPayload>({
    route: "POST /api/update/start",
    json: payload,
  });
}

export async function cancelUpdate(): Promise<UpdateCancelPayload> {
  return await apiJson<UpdateCancelPayload>({
    route: "POST /api/update/cancel",
  });
}
