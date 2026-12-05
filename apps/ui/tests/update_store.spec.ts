import { describe, expect, test, vi } from "vitest";

import { json, route, stubFetch } from "./fetch_stub";

const server = stubFetch();

describe("update store", () => {
  test("a start the server refuses as already running says so", async () => {
    server.use(
      route("POST /api/update/start", () =>
        json(
          { detail: "Update already in progress" },
          { status: 409, statusText: "Conflict" },
        ),
      ),
    );
    vi.resetModules();
    const app = await import("../src/app_store");
    const store = await import("../src/pages/update/update_store");
    store.ssid.value = "Shop Wi-Fi";

    await store.startUpdate();

    expect(app.errorBanner.value).toBe("An update is already in progress.");
  });

  test("any other refused start names the server's reason", async () => {
    server.use(
      route("POST /api/update/start", () =>
        json(
          { detail: "Wi-Fi password is too short" },
          { status: 400, statusText: "Bad Request" },
        ),
      ),
    );
    vi.resetModules();
    const app = await import("../src/app_store");
    const store = await import("../src/pages/update/update_store");
    store.ssid.value = "Shop Wi-Fi";

    await store.startUpdate();

    expect(app.errorBanner.value).toBe(
      "Failed to start update.\nWi-Fi password is too short",
    );
  });
});
