import { describe, expect, test } from "vitest";

import { getHealthStatus } from "../src/api/system";
import { getUpdateInternetStatus, getUpdateStatus } from "../src/api/update";
import { json, route, stubFetch } from "./fetch_stub";
import {
  createHealthyUpdateStatus,
  createIdleUpdateStatus,
  createUsbInternetStatus,
} from "./maintenance_payload_test_support";

const server = stubFetch();

describe("update HTTP runtime boundary validation", () => {
  test("accepts a schema-valid update status response", async () => {
    server.use(
      route("GET /api/update/status", () => json(createIdleUpdateStatus())),
    );

    await expect(getUpdateStatus()).resolves.toMatchObject({
      state: "idle",
      transport: "wifi",
    });
  });

  test("rejects malformed update status payloads at the API boundary", async () => {
    server.use(
      route("GET /api/update/status", () =>
        json({ ...createIdleUpdateStatus(), state: "checking" }),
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
          ...createUsbInternetStatus(),
          ipv4_addresses: ["10.0.0.2", 42],
        }),
      ),
    );

    await expect(getUpdateInternetStatus()).rejects.toThrow(
      /Invalid USB internet status response: \/ipv4_addresses\/1/,
    );
  });
});
