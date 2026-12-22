import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { apiJson, apiUrl, NetworkError } from "../src/api/http";
import { scanSettingsObdDevices } from "../src/api/speed_source";
import { createDeferred } from "./deferred_test_helpers";
import { json, route, stubFetch } from "./fetch_stub";

const server = stubFetch();

const noAnswer = () => new Promise<Response>(() => {});

/** An answer whose body only ends when the request is aborted. */
function endlessBody(request: Request): Response {
  return {
    headers: new Headers({ "content-type": "application/json" }),
    ok: true,
    status: 200,
    statusText: "OK",
    text: () =>
      new Promise<string>((_resolve, reject) => {
        request.signal.addEventListener("abort", () =>
          reject(request.signal.reason),
        );
      }),
  } as Response;
}

describe("the request timeout", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  test("ends a call without an answer, with and without a caller's signal", async () => {
    server.use(
      route("GET /api/health", noAnswer),
      route("GET /api/history", noAnswer),
    );
    const { signal } = new AbortController();
    const calls = Promise.allSettled([
      apiJson({ route: "GET /api/health" }),
      apiJson({ route: "GET /api/history", signal }),
    ]);

    await vi.advanceTimersByTimeAsync(10_000);
    const timedOut = {
      status: "rejected",
      reason: expect.objectContaining({ name: "TimeoutError" }),
    };
    expect(await calls).toEqual([timedOut, timedOut]);
  });

  test("is longer for an OBD scan, and an answer clears it", async () => {
    const response = createDeferred<Response>();
    server.use(route("POST /api/settings/obd/scan", () => response.promise));
    const scan = scanSettingsObdDevices();

    await vi.advanceTimersByTimeAsync(34_999);
    response.resolve(json({ devices: [] }));
    await expect(scan).resolves.toEqual({ devices: [] });
    expect(vi.getTimerCount()).toBe(0);
  });

  test("still runs while the body is read", async () => {
    server.use(route("GET /api/health", endlessBody));
    const refused = expect(
      apiJson({ route: "GET /api/health", timeoutMs: 10 }),
    ).rejects.toMatchObject({ name: "TimeoutError" });

    await vi.advanceTimersByTimeAsync(10);
    await refused;
    expect(vi.getTimerCount()).toBe(0);
  });

  test("gives way to a caller's abort while the body is read", async () => {
    server.use(route("GET /api/health", endlessBody));
    const caller = new AbortController();
    const refused = expect(
      apiJson({
        route: "GET /api/health",
        signal: caller.signal,
        timeoutMs: 10,
      }),
    ).rejects.toThrow("user canceled");

    await vi.advanceTimersByTimeAsync(5);
    caller.abort(new DOMException("user canceled", "AbortError"));
    await refused;
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("apiJson", () => {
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
