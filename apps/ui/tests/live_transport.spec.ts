import { afterEach, expect, test, vi } from "vitest";

import type { LiveWsPayload } from "../src/contracts/ws_payload_types";
import { json, route, stubFetch } from "./fetch_stub";

const server = stubFetch();

/** A socket the test opens and feeds by hand. */
class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static last: FakeWebSocket | null = null;

  readyState = FakeWebSocket.CONNECTING;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(readonly url: string) {
    FakeWebSocket.last = this;
  }

  send(): void {}

  close(): void {
    this.readyState = FakeWebSocket.CLOSED;
  }

  open(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }

  push(payload: unknown): void {
    this.onmessage?.({ data: JSON.stringify(payload) });
  }
}

const LIGHT: LiveWsPayload = {
  schema_version: "1",
  server_time: "2026-01-01T00:00:00Z",
  speed_mps: 10,
  selected_sensor_id: null,
  rotational_speeds: null,
  sensors: [
    {
      id: "s1",
      mac_address: "aa:bb:cc:dd:ee:ff",
      name: "vibe-node",
      connected: true,
      location_code: "",
      firmware_version: "",
      firmware_status: "unknown",
      sample_rate_hz: 800,
      last_seen_age_ms: 0,
      frames_total: 1,
      dropped_frames: 0,
      frame_loss_recent: false,
      frame_samples: 80,
    },
  ],
};

/** A push that carries spectra (4 of every 10 do), told apart by its fingerprint. */
function heavy(fingerprint: string): LiveWsPayload {
  return {
    ...LIGHT,
    spectra: {
      frame_fingerprint: fingerprint,
      freq: [10, 20],
      sensors: {
        s1: {
          combined_spectrum_amp_g: [0.1, 0.2],
          peak_mg: 100,
          strength_metrics: {
            vibration_strength_db: 12,
            peak_amp_g: 0.2,
            noise_floor_amp_g: 0.01,
            strength_bucket: null,
            top_peaks: [],
          },
        },
      },
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("a light push right after a heavy one keeps the heavy one's spectra", async () => {
  server.use(
    route("POST /api/system/browser-clock", () => json({ runs_corrected: 0 })),
    // The dashboard's speed status poll is not part of this test.
    route(
      "GET /api/settings/speed-source/status",
      () => new Promise<Response>(() => {}),
    ),
  );
  const frames: Array<() => void> = [];
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.stubGlobal("requestAnimationFrame", (callback: () => void) => {
    frames.push(callback);
    return frames.length;
  });
  let now = 1_000_000;
  vi.spyOn(Date, "now").mockImplementation(() => now);
  const runFrames = () => {
    while (frames.length > 0) {
      frames.shift()?.();
    }
  };
  vi.resetModules();
  const { startLive } = await import("../src/live_transport");
  const live = await import("../src/live_store");

  startLive();
  const socket = FakeWebSocket.last;
  if (socket === null) {
    throw new Error("startLive opened no socket");
  }
  socket.open();
  socket.push(heavy("fp1"));
  runFrames();
  expect(live.spectra.value.frame_fingerprint).toBe("fp1");

  // Two pushes delivered together inside the 100 ms apply window: the heavy
  // one, then a light one. Only the latest applies, with the heavy spectra.
  now += 50;
  socket.push(heavy("fp2"));
  socket.push({ ...LIGHT, speed_mps: 12 });
  now += 60;
  runFrames();
  expect(live.spectra.value.frame_fingerprint).toBe("fp2");
  expect(live.speedMps.value).toBe(12);

  // A light push on its own leaves the spectra as they are.
  now += 200;
  socket.push({ ...LIGHT, speed_mps: 13 });
  runFrames();
  expect(live.spectra.value.frame_fingerprint).toBe("fp2");
  expect(live.speedMps.value).toBe(13);
});
