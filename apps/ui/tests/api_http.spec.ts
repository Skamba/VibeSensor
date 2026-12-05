import { beforeEach, describe, expect, test } from "vitest";
import { apiJson, apiUrl, NetworkError } from "../src/api/http";
import { scanSettingsObdDevices } from "../src/api/speed_source";
import {
  createDeferred,
  installTimerHarness,
  installWindowGlobal,
} from "./async_test_helpers";
import { json, route, stubFetch } from "./fetch_stub";

const server = stubFetch();

describe("apiJson", () => {
  beforeEach(() => {
    installWindowGlobal();
  });

  test("timeout aborts with and without provided AbortSignal", async () => {
    const originalSetTimeout = globalThis.setTimeout;
    const originalClearTimeout = globalThis.clearTimeout;
    const externalController = new AbortController();

    server.use(
      route(
        "GET /api/health",
        async () => await new Promise<Response>(() => undefined),
      ),
      route(
        "GET /api/history",
        async () => await new Promise<Response>(() => undefined),
      ),
    );
    globalThis.setTimeout = ((handler: TimerHandler) => {
      if (typeof handler === "function") handler();
      return 1 as unknown as ReturnType<typeof setTimeout>;
    }) as typeof setTimeout;
    globalThis.clearTimeout = (() => {}) as typeof clearTimeout;

    try {
      const outcomes = await Promise.all([
        apiJson({ route: "GET /api/health" })
          .then(() => "resolved")
          .catch((err) => err.name || String(err)),
        apiJson({
          route: "GET /api/history",
          signal: externalController.signal,
        })
          .then(() => "resolved")
          .catch((err) => err.name || String(err)),
      ]);
      expect(outcomes).toEqual(["TimeoutError", "TimeoutError"]);
    } finally {
      globalThis.setTimeout = originalSetTimeout;
      globalThis.clearTimeout = originalClearTimeout;
    }
  });

  test("supports custom timeout overrides and clears their timers after a successful response", async () => {
    const timerHarness = installTimerHarness();
    const response = createDeferred<Response>();
    let requestedPath = "";
    let requestedMethod = "";
    server.use(
      route("POST /api/update/cancel", async (request) => {
        requestedPath = new URL(request.url).pathname;
        requestedMethod = request.method;
        return await response.promise;
      }),
    );

    try {
      const request = apiJson<{ ok: boolean }>({
        route: "POST /api/update/cancel",
        timeoutMs: 20_000,
      });

      expect(timerHarness.pendingDelays()).toEqual([20_000]);

      response.resolve(json({ ok: true }));
      await expect(request).resolves.toEqual({ ok: true });
      expect(requestedPath).toBe("/api/update/cancel");
      expect(requestedMethod).toBe("POST");
      expect(timerHarness.pendingDelays()).toEqual([]);
    } finally {
      timerHarness.restore();
    }
  });

  test("settings OBD scan uses the extended scan timeout without wall-clock delay", async () => {
    const timerHarness = installTimerHarness();
    const response = createDeferred<Response>();
    server.use(
      route("POST /api/settings/obd/scan", async () => await response.promise),
    );

    try {
      const request = scanSettingsObdDevices();

      expect(timerHarness.pendingDelays()).toEqual([35_000]);

      response.resolve(json({ devices: [] }));
      await expect(request).resolves.toEqual({ devices: [] });
      expect(timerHarness.pendingDelays()).toEqual([]);
    } finally {
      timerHarness.restore();
    }
  });

  test("keeps timeout active while reading the response body", async () => {
    const originalFetch = globalThis.fetch;
    const originalSetTimeout = globalThis.setTimeout;
    const originalClearTimeout = globalThis.clearTimeout;
    const bodyText = createDeferred<string>();
    let timeoutHandler: TimerHandler | undefined;
    let clearedTimeout = false;

    globalThis.fetch = (async (_input, _init) => {
      return {
        headers: new Headers({ "content-type": "application/json" }),
        ok: true,
        status: 200,
        statusText: "OK",
        text: async () => await bodyText.promise,
      } as Response;
    }) as typeof fetch;
    globalThis.setTimeout = ((handler: TimerHandler) => {
      timeoutHandler = handler;
      return 1 as unknown as ReturnType<typeof setTimeout>;
    }) as typeof setTimeout;
    globalThis.clearTimeout = (() => {
      clearedTimeout = true;
    }) as typeof clearTimeout;

    try {
      const request = apiJson({ route: "GET /api/health", timeoutMs: 10 });
      await Promise.resolve();
      expect(clearedTimeout).toBe(false);
      if (typeof timeoutHandler === "function") timeoutHandler();
      bodyText.reject(new DOMException("Request timed out.", "AbortError"));
      await expect(request).rejects.toMatchObject({ name: "AbortError" });
      expect(clearedTimeout).toBe(true);
    } finally {
      globalThis.fetch = originalFetch;
      globalThis.setTimeout = originalSetTimeout;
      globalThis.clearTimeout = originalClearTimeout;
    }
  });

  test("external abort wins over timeout while reading the response body", async () => {
    const originalFetch = globalThis.fetch;
    const originalSetTimeout = globalThis.setTimeout;
    const originalClearTimeout = globalThis.clearTimeout;
    const externalController = new AbortController();
    const bodyText = createDeferred<string>();
    let timeoutHandler: TimerHandler | undefined;
    let requestSignal: AbortSignal | undefined;

    globalThis.fetch = (async (_input, init) => {
      requestSignal = init?.signal ?? undefined;
      requestSignal?.addEventListener("abort", () => {
        bodyText.reject(requestSignal?.reason);
      });
      return {
        headers: new Headers({ "content-type": "application/json" }),
        ok: true,
        status: 200,
        statusText: "OK",
        text: async () => await bodyText.promise,
      } as Response;
    }) as typeof fetch;
    globalThis.setTimeout = ((handler: TimerHandler) => {
      timeoutHandler = handler;
      return 1 as unknown as ReturnType<typeof setTimeout>;
    }) as typeof setTimeout;
    globalThis.clearTimeout = (() => {}) as typeof clearTimeout;

    try {
      const request = apiJson({
        route: "GET /api/health",
        signal: externalController.signal,
        timeoutMs: 10,
      });
      await Promise.resolve();
      externalController.abort(new DOMException("user canceled", "AbortError"));
      await expect(request).rejects.toThrow("user canceled");
      if (typeof timeoutHandler === "function") timeoutHandler();
      expect(requestSignal?.reason).toMatchObject({ message: "user canceled" });
    } finally {
      globalThis.fetch = originalFetch;
      globalThis.setTimeout = originalSetTimeout;
      globalThis.clearTimeout = originalClearTimeout;
    }
  });

  test("handles 204, text response, invalid JSON and non-2xx JSON detail", async () => {
    server.use(
      route(
        "DELETE /api/history/r1",
        () => new Response(null, { status: 204, statusText: "No Content" }),
      ),
      route(
        "GET /api/history/r1",
        () => new Response("plain-text", { status: 200, statusText: "OK" }),
      ),
      route(
        "GET /api/history",
        () =>
          new Response("{nope", {
            status: 200,
            statusText: "OK",
            headers: { "content-type": "application/json" },
          }),
      ),
      route("GET /api/health", () =>
        json(
          { detail: "bad request detail" },
          { status: 400, statusText: "Bad Request" },
        ),
      ),
    );

    const payload204 = await apiJson({
      route: "DELETE /api/history/{run_id}",
      params: { run_id: "r1" },
    });
    const payloadText = await apiJson({
      route: "GET /api/history/{run_id}",
      params: { run_id: "r1" },
    });
    await expect(apiJson({ route: "GET /api/history" })).rejects.toThrow(
      /Invalid JSON response \(200 OK\)/,
    );
    await expect(apiJson({ route: "GET /api/health" })).rejects.toThrow(
      "bad request detail",
    );
    expect(payload204).toBeUndefined();
    expect(payloadText).toBe("plain-text");
  });

  test("a non-2xx error carries its HTTP status beside the server's detail", async () => {
    server.use(
      route("POST /api/update/start", () =>
        json(
          { detail: "Update already in progress" },
          { status: 409, statusText: "Conflict" },
        ),
      ),
      route(
        "GET /api/update/status",
        () =>
          new Response("gateway down", {
            status: 502,
            statusText: "Bad Gateway",
          }),
      ),
    );

    const conflict = await apiJson({
      route: "POST /api/update/start",
      json: {},
    }).catch((error: unknown) => error);
    expect(conflict).toBeInstanceOf(Error);
    expect(conflict).toMatchObject({
      message: "Update already in progress",
      status: 409,
    });
    await expect(
      apiJson({ route: "GET /api/update/status" }),
    ).rejects.toMatchObject({
      message: "502 Bad Gateway: gateway down",
      status: 502,
    });
  });

  test("a fetch that never reaches the server rejects with NetworkError", async () => {
    server.use(
      route("GET /api/health", () =>
        Promise.reject(new TypeError("Failed to fetch")),
      ),
    );

    const error = await apiJson({ route: "GET /api/health" }).catch(
      (reason: unknown) => reason,
    );
    expect(error).toBeInstanceOf(NetworkError);
    expect(error).toMatchObject({ message: "Failed to fetch" });
  });

  test("a call fills in its path parameters, query and JSON body", async () => {
    let seen: { url: string; type: string | null; body: unknown } | null = null;
    server.use(
      route("PUT /api/settings/cars/a%2Fb", async (request) => {
        seen = {
          url: request.url,
          type: request.headers.get("content-type"),
          body: await request.json(),
        };
        return json({ cars: [], active_car_id: null });
      }),
    );

    await apiJson({
      route: "PUT /api/settings/cars/{car_id}",
      params: { car_id: "a/b" },
      json: { name: "Golf" },
    });
    expect(seen).toEqual({
      url: "http://vibesensor.test/api/settings/cars/a%2Fb",
      type: "application/json",
      body: { name: "Golf" },
    });
    expect(
      apiUrl({
        route: "GET /api/history/{run_id}/report.pdf",
        params: { run_id: "run 1" },
        query: { lang: "nl" },
      }),
    ).toBe("/api/history/run%201/report.pdf?lang=nl");
  });
});
