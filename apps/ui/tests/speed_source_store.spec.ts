import { expect, test, vi } from "vitest";

import { json, route, stubFetch } from "./fetch_stub";

const server = stubFetch();

const PAIRED = {
  configured_device_mac: "AA:BB:CC:DD:EE:FF",
  configured_device_name: "OBDII",
  connected: false,
  paired: true,
  trusted: true,
  rfcomm_channel: 1,
};

test("a pairing that succeeded reads as paired even when reloading the source fails", async () => {
  server.use(
    route("POST /api/settings/obd/pair", () => json(PAIRED)),
    route("GET /api/settings/speed-source", () =>
      json({ detail: "settings store busy" }, { status: 503 }),
    ),
    // The shell's status polls are not part of this test.
    route("GET /api/settings/speed-source/status", () => new Promise(() => {})),
  );
  vi.resetModules();
  const app = await import("../src/app_store");
  const settings = await import("../src/settings_store");
  const store = await import("../src/pages/speed_source/speed_source_store");

  const pairing = store.pairDevice("AA:BB:CC:DD:EE:FF");
  await vi.waitFor(() => expect(store.pairingMac.value).toBeNull());
  await pairing;
  expect(settings.speedSettings.obdDeviceMac.value).toBe("AA:BB:CC:DD:EE:FF");
  expect(store.scanStatus.value).toBe("Adapter paired and saved.");
  // The reload's own failure is still reported.
  expect(app.errorBanner.value).toBe("settings store busy");
});

test("a failed speed-source load still opens Settings and shows the failure in the tab", async () => {
  let failing = true;
  server.use(
    route("GET /api/settings/speed-source", () =>
      failing
        ? json({ detail: "settings store locked" }, { status: 500 })
        : json({
            speed_source: "manual",
            manual_speed_kph: 80,
            stale_timeout_s: 10,
          }),
    ),
    // Opening Settings refreshes the live status once; it is not part of this test.
    route("GET /api/settings/speed-source/status", () =>
      json({ detail: "not under test" }, { status: 503 }),
    ),
  );
  vi.resetModules();
  const app = await import("../src/app_store");
  const settings = await import("../src/settings_store");
  const store = await import("../src/pages/speed_source/speed_source_store");

  app.navigate("settingsView", "speedSourceTab");
  await vi.waitFor(() => expect(app.activeView.value).toBe("settingsView"));
  expect(store.loadFailure.value).toBe("settings store locked");

  failing = false;
  await store.retryLoad();
  expect(store.loadFailure.value).toBeNull();
  expect(settings.speedSettings.source.value).toBe("manual");
});
