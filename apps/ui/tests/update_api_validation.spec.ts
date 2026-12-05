import { beforeEach, describe, expect, test } from "vitest";

import { getHealthStatus } from "../src/api/system";
import { getUpdateInternetStatus, getUpdateStatus } from "../src/api/update";
import { installWindowGlobal } from "./async_test_helpers";
import { json, route, stubFetch } from "./fetch_stub";
import { createHealthyUpdateStatus } from "./maintenance_payload_test_support";

const server = stubFetch();

function makeUpdateStatusPayload() {
  return {
    state: "idle",
    phase: "idle",
    transport: "wifi",
    started_at: null,
    finished_at: null,
    last_success_at: null,
    phase_started_at: null,
    phase_elapsed_s: null,
    updated_at: null,
    ssid: null,
    uplink_interface: null,
    issues: [],
    log_tail: [],
    exit_code: null,
    runtime: {
      version: "1.2.3",
      commit: "abcdef1234567890",
      ui_source_hash: "ui-hash",
      static_assets_hash: "assets-hash",
      static_build_source_hash: "build-hash",
      static_build_commit: "build-commit",
      assets_verified: true,
      has_packaged_static: true,
    },
  };
}

function makeUsbInternetStatusPayload() {
  return {
    detected: true,
    usable: true,
    interface_name: "usb0",
    connection_name: "USB uplink",
    driver: "cdc_ether",
    ipv4_addresses: ["10.0.0.2"],
    gateway: "10.0.0.1",
    has_default_route: true,
    diagnostic: "USB internet is ready on usb0.",
  };
}

describe("update HTTP runtime boundary validation", () => {
  beforeEach(() => {
    installWindowGlobal();
  });

  test("accepts a schema-valid update status response", async () => {
    server.use(
      route("GET /api/update/status", () => json(makeUpdateStatusPayload())),
    );

    await expect(getUpdateStatus()).resolves.toMatchObject({
      state: "idle",
      transport: "wifi",
    });
  });

  test("rejects malformed update status payloads at the API boundary", async () => {
    server.use(
      route("GET /api/update/status", () =>
        json({ ...makeUpdateStatusPayload(), state: "checking" }),
      ),
    );

    await expect(getUpdateStatus()).rejects.toThrow(
      /Invalid update status response: \/state/,
    );
  });

  test("accepts a schema-valid health response", async () => {
    server.use(
      route("GET /api/health", () => json(createHealthyUpdateStatus())),
    );

    await expect(getHealthStatus()).resolves.toEqual(
      createHealthyUpdateStatus(),
    );
  });

  test("rejects malformed health payloads at the API boundary", async () => {
    // One bad field in an otherwise valid payload, so the field named is the cause.
    const healthy = createHealthyUpdateStatus();
    server.use(
      route("GET /api/health", () =>
        json({
          ...healthy,
          data_loss: { ...healthy.data_loss, parse_errors: "bad" },
        }),
      ),
    );

    await expect(getHealthStatus()).rejects.toThrow(
      /Invalid health status response: \/data_loss\/parse_errors/,
    );
  });

  test("rejects malformed USB internet payloads at the API boundary", async () => {
    server.use(
      route("GET /api/update/internet-status", () =>
        json({
          ...makeUsbInternetStatusPayload(),
          ipv4_addresses: ["10.0.0.2", 42],
        }),
      ),
    );

    await expect(getUpdateInternetStatus()).rejects.toThrow(
      /Invalid USB internet status response: \/ipv4_addresses\/1/,
    );
  });
});
