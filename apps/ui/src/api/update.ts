import * as v from "valibot";

import { contractParser } from "../runtime_boundary_validation";
import { apiJson } from "./http";
import type {
  UpdateCancelPayload,
  UpdateStartPayload,
  UpdateStartRequestPayload,
  UpdateStatusPayload,
  UsbInternetStatusPayload,
} from "./types";

// An update can replace the server under an open page, so the page checks
// what the maintenance endpoints answer before it shows it.

const optionalString = v.optional(v.nullable(v.string()));
const optionalNumber = v.optional(v.nullable(v.number()));

const parseUpdateStatus = contractParser<UpdateStatusPayload>()(
  "update status response",
  v.object({
    state: v.picklist(["idle", "running", "success", "failed"]),
    phase: v.picklist([
      "idle",
      "validating",
      "stopping_hotspot",
      "connecting_wifi",
      "connecting_usb_internet",
      "checking",
      "downloading",
      "installing",
      "restoring_hotspot",
      "done",
    ]),
    transport: v.picklist(["wifi", "usb_internet"]),
    ssid: optionalString,
    uplink_interface: optionalString,
    started_at: optionalNumber,
    phase_started_at: optionalNumber,
    phase_elapsed_s: optionalNumber,
    finished_at: optionalNumber,
    last_success_at: optionalNumber,
    exit_code: optionalNumber,
    issues: v.array(
      v.object({ phase: v.string(), message: v.string(), detail: v.string() }),
    ),
    log_tail: v.array(v.string()),
    runtime: v.object({
      version: v.string(),
      commit: v.string(),
      static_assets_hash: v.string(),
      assets_verified: v.boolean(),
    }),
  }),
);

const parseUsbInternetStatus = contractParser<UsbInternetStatusPayload>()(
  "USB internet status response",
  v.object({
    detected: v.boolean(),
    usable: v.boolean(),
    interface_name: optionalString,
    connection_name: optionalString,
    driver: optionalString,
    ipv4_addresses: v.array(v.string()),
    gateway: optionalString,
    has_default_route: v.boolean(),
    diagnostic: v.string(),
  }),
);

export async function getUpdateStatus(): Promise<UpdateStatusPayload> {
  return parseUpdateStatus(await apiJson({ route: "GET /api/update/status" }));
}

export async function getUpdateInternetStatus(): Promise<UsbInternetStatusPayload> {
  return parseUsbInternetStatus(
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
