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

test("a failing adapter status still updates the speed status and is flagged on its own", async () => {
  let connection = "connected";
  let statusFails = false;
  server.use(
    route("GET /api/settings/speed-source", () =>
      json({
        speed_source: "obd2",
        manual_speed_kph: null,
        stale_timeout_s: 10,
        obd_device_mac: "AA:BB:CC:DD:EE:FF",
        obd_device_name: "OBDII",
      }),
    ),
    route("GET /api/settings/speed-source/status", () =>
      statusFails
        ? json({ detail: "status unavailable" }, { status: 503 })
        : json({
            speed_source: "obd2",
            connection_state: connection,
            fallback_active: false,
            effective_speed_kmh: 50,
          }),
    ),
    // bluetoothctl took longer than the UI waits.
    route("GET /api/settings/obd/status", () =>
      json({ detail: "bluetoothctl timed out" }, { status: 500 }),
    ),
  );
  vi.resetModules();
  const app = await import("../src/app_store");
  const settings = await import("../src/settings_store");
  await import("../src/pages/speed_source/speed_source_store");

  app.navigate("settingsView", "speedSourceTab");
  await vi.waitFor(() => expect(app.activeView.value).toBe("settingsView"));
  connection = "disconnected";
  await settings.refreshSpeedStatus();
  expect(settings.speedStatus.value?.connection_state).toBe("disconnected");
  expect(settings.obdStatusFailed.value).toBe(true);
  expect(settings.speedStatusFailed.value).toBe(false);

  // The speed status itself failing marks it out of date until it answers.
  statusFails = true;
  await settings.refreshSpeedStatus();
  expect(settings.speedStatusFailed.value).toBe(true);
  expect(settings.speedStatus.value?.connection_state).toBe("disconnected");
  statusFails = false;
  await settings.refreshSpeedStatus();
  expect(settings.speedStatusFailed.value).toBe(false);
});
