import { expect, test, vi } from "vitest";

import { createDeferred } from "./deferred_test_helpers";
import { json, route, stubFetch } from "./fetch_stub";

const server = stubFetch();

async function loadStores() {
  vi.resetModules();
  const app = await import("../src/app_store");
  const store = await import("../src/pages/esp_flash/esp_flash_store");
  return { app, store };
}

test("a port listing that fails tells the user and never rejects", async () => {
  server.use(
    route("GET /api/esp-flash/ports", () =>
      json({ detail: "serial scan failed" }, { status: 500 }),
    ),
  );
  const { app, store } = await loadStores();
  await expect(store.refreshPorts()).resolves.toBeUndefined();
  expect(app.errorBanner.value).toBe("serial scan failed");
});

test("an older port listing failing after a newer one stays quiet", async () => {
  const older = createDeferred<Response>();
  let listings = 0;
  server.use(
    route("GET /api/esp-flash/ports", () => {
      listings += 1;
      return listings === 1
        ? older.promise
        : json({ ports: [{ port: "/dev/ttyUSB0", description: "CP2102" }] });
    }),
  );
  const { app, store } = await loadStores();
  const first = store.refreshPorts();
  await store.refreshPorts();
  older.resolve(json({ detail: "serial scan failed" }, { status: 500 }));
  await first;
  expect(app.errorBanner.value).toBeNull();
  expect(store.flashView.value.ports.map((port) => port.port)).toEqual([
    "/dev/ttyUSB0",
  ]);
});
