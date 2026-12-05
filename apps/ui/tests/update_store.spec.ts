import { describe, expect, test, vi } from "vitest";

import type { UpdateStatusPayload } from "../src/api/types";
import { json, route, stubFetch } from "./fetch_stub";
import {
  createHealthyUpdateStatus,
  createIdleUpdateStatus,
  createUsbInternetStatus,
} from "./maintenance_payload_test_support";

const server = stubFetch();

/** Serves the Update tab's three polled endpoints; `status` answers each status poll. */
function serveUpdateTab(status: () => unknown): { statusPolls: () => number } {
  let polls = 0;
  server.use(
    route("GET /api/update/status", () => {
      polls += 1;
      return json(status());
    }),
    route("GET /api/health", () => json(createHealthyUpdateStatus())),
    route("GET /api/update/internet-status", () =>
      json(createUsbInternetStatus()),
    ),
  );
  return { statusPolls: () => polls };
}

/** Fresh store modules with the Update tab open, so its poll runs. */
async function openUpdateTab() {
  vi.resetModules();
  const app = await import("../src/app_store");
  const store = await import("../src/pages/update/update_store");
  app.settingsTab.value = "updateTab";
  app.activeView.value = "settingsView";
  return { app, store };
}

/** Leaves the tab (stopping the poll), then opens it again: one more poll. */
async function reopenUpdateTab(
  app: typeof import("../src/app_store"),
  served: { statusPolls: () => number },
): Promise<void> {
  const before = served.statusPolls();
  app.activeView.value = "dashboardView";
  app.activeView.value = "settingsView";
  await vi.waitFor(() => expect(served.statusPolls()).toBe(before + 1));
  await new Promise((resolve) => setTimeout(resolve, 0));
}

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

  test("a status the validator refuses shows catalog text, in Dutch too", async () => {
    serveUpdateTab(() => ({ ...createIdleUpdateStatus(), state: "exploded" }));
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    vi.resetModules();
    const i18n = await import("../src/i18n");
    await i18n.setLanguage("nl");
    const app = await import("../src/app_store");
    await import("../src/pages/update/update_store");
    app.settingsTab.value = "updateTab";
    app.activeView.value = "settingsView";
    try {
      await vi.waitFor(() =>
        expect(app.errorBanner.value).toBe(
          "De server stuurde een status die deze pagina niet kan lezen. Herlaad de pagina.",
        ),
      );
      // The validator's detail goes to the log, not to the driver.
      expect(warn).toHaveBeenCalledWith(
        "Rejected a maintenance status response",
        expect.objectContaining({
          message: expect.stringMatching(
            /^Invalid update status response: \/state/,
          ),
        }),
      );
    } finally {
      app.activeView.value = "dashboardView";
      await i18n.setLanguage("en");
      warn.mockRestore();
    }
  });

  test("the last Wi-Fi network fills the SSID once; a cleared field stays empty", async () => {
    const served = serveUpdateTab(() =>
      createIdleUpdateStatus({ transport: "wifi", ssid: "Shop Wi-Fi" }),
    );
    const { app, store } = await openUpdateTab();
    try {
      await vi.waitFor(() => expect(store.ssid.value).toBe("Shop Wi-Fi"));
      store.ssid.value = "";
      await reopenUpdateTab(app, served);
      expect(store.ssid.value).toBe("");
    } finally {
      app.activeView.value = "dashboardView";
    }
  });

  test("while a job runs, the form follows the transport it uses", async () => {
    let transport: UpdateStatusPayload["transport"] = "usb_internet";
    const served = serveUpdateTab(() =>
      createIdleUpdateStatus({
        state: "running",
        phase: "downloading",
        transport,
      }),
    );
    const { app, store } = await openUpdateTab();
    try {
      expect(store.transportChoice.value).toBe("wifi");
      await vi.waitFor(() =>
        expect(store.transportChoice.value).toBe("usb_internet"),
      );
      transport = "wifi";
      await reopenUpdateTab(app, served);
      expect(store.transportChoice.value).toBe("wifi");
    } finally {
      app.activeView.value = "dashboardView";
    }
  });
});
