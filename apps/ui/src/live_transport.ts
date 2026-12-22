import { batch, computed, effect } from "@preact/signals";

import { isDemoMode } from "./app_store";
import { reportClock } from "./clock_report";
import { DEMO_CAR, demoPayload } from "./demo";
import { type LivePayload, parseLivePayload } from "./live_payload";
import {
  sensors,
  hasReceivedPayload,
  type LivePayloadProblem,
  payloadError,
  rotationalSpeeds,
  selectedSensorId,
  spectra,
  speedMps,
  syncSelection,
  wsState,
} from "./live_store";
import { analysisTuning, applyCars } from "./settings_store";
import { openLiveSocket } from "./ws";

/** Applies at most one payload per frame and every 100 ms. */
const MIN_APPLY_INTERVAL_MS = 100;

let started = false;
let pending: unknown = null;
let frameQueued = false;
let lastAppliedAtMs = 0;

function reject(problem: LivePayloadProblem): void {
  // Once per distinct problem: a broken feed repeats it every frame.
  const previous = payloadError.peek();
  if (previous?.kind !== problem.kind || previous.detail !== problem.detail) {
    console.warn("Rejected a live payload", problem.detail);
    payloadError.value = problem;
  }
}

function apply(payload: unknown): void {
  // The server sends this in place of a payload it failed to build.
  if ((payload as { error?: unknown }).error === "payload_build_failed") {
    reject({
      kind: "server_build_failed",
      detail: "The server could not build the live payload.",
    });
    return;
  }
  let live: LivePayload;
  try {
    live = parseLivePayload(payload);
  } catch (error) {
    reject({
      kind: "invalid_payload",
      detail: error instanceof Error ? error.message : String(error),
    });
    return;
  }
  batch(() => {
    payloadError.value = null;
    sensors.value = live.sensors;
    // The same spectra again: keep the object, so the chart does not redraw.
    if (
      live.spectra &&
      (live.spectra.fingerprint === null ||
        live.spectra.fingerprint !== spectra.value.fingerprint)
    ) {
      spectra.value = live.spectra;
    }
    speedMps.value = live.speed_mps;
    rotationalSpeeds.value = live.rotational_speeds;
    syncSelection();
  });
}

function scheduleApply(): void {
  if (frameQueued) {
    return;
  }
  frameQueued = true;
  requestAnimationFrame(() => {
    frameQueued = false;
    const now = Date.now();
    if (now - lastAppliedAtMs < MIN_APPLY_INTERVAL_MS) {
      scheduleApply();
      return;
    }
    const payload = pending;
    if (payload === null) {
      return;
    }
    pending = null;
    lastAppliedAtMs = now;
    apply(payload);
  });
}

function carriesSpectra(payload: unknown): payload is { spectra: unknown } {
  return (
    typeof payload === "object" &&
    payload !== null &&
    (payload as { spectra?: unknown }).spectra !== undefined
  );
}

/**
 * Keeps the latest payload for the next apply. Only some pushes carry
 * `spectra`, so a light one arriving before the apply keeps the spectra of the
 * heavy one it supersedes (Wi-Fi often delivers several pushes at once).
 */
function receive(payload: unknown): void {
  hasReceivedPayload.value = true;
  pending =
    carriesSpectra(pending) &&
    !carriesSpectra(payload) &&
    typeof payload === "object" &&
    payload !== null
      ? { ...payload, spectra: pending.spectra }
      : payload;
  scheduleApply();
}

/** Connects to the live feed, or plays the canned demo payload with `?demo`. */
export function startLive(): void {
  if (started) {
    return;
  }
  started = true;
  if (isDemoMode()) {
    applyCars({
      cars: [
        {
          ...DEMO_CAR,
          aspects: { ...DEMO_CAR.aspects, ...analysisTuning.value },
        },
      ],
      active_car_id: DEMO_CAR.id,
    });
    wsState.value = "connected";
    receive(demoPayload());
    return;
  }
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const socket = openLiveSocket(`${protocol}//${window.location.host}/ws`, {
    state: (state) => {
      wsState.value = state;
    },
    payload: receive,
  });
  // Both run again on every reconnect.
  const linkUp = computed(
    () => wsState.value === "connected" || wsState.value === "no_data",
  );
  effect(() => {
    if (linkUp.value) {
      void reportClock();
    }
  });
  effect(() => {
    if (linkUp.value) {
      socket.send({ sensor_id: selectedSensorId.value });
    }
  });
}
