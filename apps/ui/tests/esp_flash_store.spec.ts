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

test("a flash status that cannot be read tells the user", async () => {
  server.use(
    route("GET /api/esp-flash/status", () =>
      json({ detail: "flash service down" }, { status: 503 }),
    ),
    route("GET /api/esp-flash/history", () => json({ attempts: [] })),
    route("GET /api/esp-flash/logs", () =>
      json({ lines: [], next_index: 0, eof: true }),
    ),
    route("GET /api/esp-flash/ports", () => json({ ports: [] })),
  );
  const { app } = await loadStores();
  app.navigate("settingsView", "espFlashTab");
  await vi.waitFor(() =>
    expect(app.errorBanner.value).toBe("flash service down"),
  );
});

test("a flash status the page cannot read is reported in catalog text", async () => {
  server.use(
    route(
      "GET /api/esp-flash/status",
      () =>
        new Response("{truncated", {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    ),
    route("GET /api/esp-flash/ports", () => json({ ports: [] })),
  );
  const { app } = await loadStores();
  app.navigate("settingsView", "espFlashTab");
  await vi.waitFor(() =>
    expect(app.errorBanner.value).toBe(
      "The server sent an answer this page cannot read. Reload the page.",
    ),
  );
});
