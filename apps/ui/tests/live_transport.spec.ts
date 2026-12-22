import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { LiveWsPayload } from "../src/contracts/ws_payload_types";
import { FakeWebSocket } from "./fake_web_socket";
import { json, route, stubFetch } from "./fetch_stub";
import { makeLivePayload, makeSensor, makeSpectrum } from "./live_fixtures";

const server = stubFetch();
const LIGHT = makeLivePayload({ sensors: [makeSensor("s1")] });

/** A push that carries spectra (4 of every 10 do), told apart by its fingerprint. */
function heavy(fingerprint: string): LiveWsPayload {
  const { freq, combined, ...rest } = makeSpectrum();
  return {
    ...LIGHT,
    spectra: {
      frame_fingerprint: fingerprint,
      freq,
      sensors: { s1: { ...rest, combined_spectrum_amp_g: combined } },
    },
  };
}

let live: typeof import("../src/live_store");
let frames: Array<() => void>;
let clockReports: Array<{ epoch_ms: number; time_zone: string }>;
let runsCorrected: number;

/** Delivers one push and lets the page apply it. */
function deliver(...payloads: unknown[]): void {
  for (const payload of payloads) {
    FakeWebSocket.last().push(payload);
  }
  vi.advanceTimersByTime(200);
  while (frames.length > 0) {
    frames.shift()?.();
  }
}

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: 1_700_000_000_000 });
  vi.stubGlobal("WebSocket", FakeWebSocket);
  frames = [];
  vi.stubGlobal("requestAnimationFrame", (run: () => void) => frames.push(run));
  clockReports = [];
  runsCorrected = 0;
  server.use(
    route("POST /api/system/browser-clock", async (request) => {
      clockReports.push(await request.json());
      return runsCorrected < 0
        ? json({ detail: "offline" }, { status: 503 })
        : json({ runs_corrected: runsCorrected });
    }),
    // The dashboard's speed status poll is not part of these tests.
    route(
      "GET /api/settings/speed-source/status",
      () => new Promise<Response>(() => {}),
    ),
  );
  vi.resetModules();
  FakeWebSocket.all = [];
  const { startLive } = await import("../src/live_transport");
  live = await import("../src/live_store");
  startLive();
  FakeWebSocket.last().open();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("applying payloads", () => {
  test("a light push right after a heavy one keeps the heavy one's spectra", () => {
    deliver(heavy("fp1"));
    expect(live.spectra.value.fingerprint).toBe("fp1");

    // Two pushes delivered together: only the latest applies, with the heavy
    // one's spectra.
    deliver(heavy("fp2"), { ...LIGHT, speed_mps: 12 });
    expect(live.spectra.value.fingerprint).toBe("fp2");
    expect(live.speedMps.value).toBe(12);

    // A light push on its own leaves the spectra as they are.
    deliver({ ...LIGHT, speed_mps: 13 });
    expect(live.spectra.value.fingerprint).toBe("fp2");
    expect(live.speedMps.value).toBe(13);
  });

  test("the same spectra again keep their object, so the chart does not redraw", () => {
    deliver(heavy("fp1"));
    const first = live.spectra.value;
    deliver(heavy("fp1"));
    expect(live.spectra.value).toBe(first);
  });

  test("tells a payload the server failed to build from an invalid one", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    deliver({ error: "payload_build_failed" });
    expect(live.payloadError.value?.kind).toBe("server_build_failed");
    deliver({ error: "something_else" });
    expect(live.payloadError.value?.kind).toBe("invalid_payload");
    // A broken feed repeats its problem every frame: logged once.
    deliver({ error: "something_else" });
    expect(warn).toHaveBeenCalledTimes(2);
    deliver(LIGHT);
    expect(live.payloadError.value).toBeNull();
  });

  test("selects the first connected sensor and replaces a selection that disappeared", () => {
    const off = makeSensor("off", { connected: false });
    const selected = (sensors: LiveWsPayload["sensors"]) => {
      deliver({ ...LIGHT, sensors });
      return live.selectedSensorId.value;
    };
    expect(selected([off, makeSensor("on")])).toBe("on");
    expect(selected([off])).toBe("off");
    expect(selected([])).toBeNull();
  });
});

describe("on every (re)connect", () => {
  /** Drops the link and opens the socket the page replaces it with. */
  function reconnect(): void {
    // The page comes back with its socket gone: it reconnects at once.
    FakeWebSocket.last().close();
    document.dispatchEvent(new Event("visibilitychange"));
    FakeWebSocket.last().open();
  }

  test("sends the selected sensor, and again when it changes", () => {
    const first = FakeWebSocket.last();
    live.selectedSensorId.value = "a";
    deliver(LIGHT);
    live.selectedSensorId.value = "b";
    expect(first.sent.slice(-2)).toEqual([
      { sensor_id: "s1" },
      { sensor_id: "b" },
    ]);
    reconnect();
    expect(FakeWebSocket.last()).not.toBe(first);
    expect(FakeWebSocket.last().sent).toEqual([{ sensor_id: "b" }]);
  });

  test("reports the browser clock; one that re-dated runs reloads History", async () => {
    await vi.waitFor(() => expect(clockReports).toHaveLength(1));
    expect(clockReports[0]).toEqual({
      epoch_ms: 1_700_000_000_000,
      time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    });
    expect(live.runsChanged.value).toBe(0);

    // The Pi clock was set: runs recorded on the unset clock got their true times.
    runsCorrected = 2;
    reconnect();
    await vi.waitFor(() => expect(live.runsChanged.value).toBe(1));

    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    runsCorrected = -1;
    reconnect();
    await vi.waitFor(() =>
      expect(warn).toHaveBeenCalledWith(
        "Browser clock report failed",
        expect.any(Error),
      ),
    );
  });
});
