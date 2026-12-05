import { batch, effect } from "@preact/signals";

import { isDemoMode } from "./app_store";
import { createClockReporter } from "./clock_report";
import { DEMO_CAR, demoPayload } from "./demo";
import {
  sensors,
  hasReceivedPayload,
  payloadError,
  rotationalSpeeds,
  selectedSensorId,
  spectra,
  speedMps,
  syncSelection,
  wsState,
} from "./live_store";
import { createSelectionSender, mergeSpectra } from "./live_sync";
import { adaptServerPayload, ServerPayloadBuildError } from "./server_payload";
import { analysisTuning, applyCars } from "./settings_store";
import { uiLogger } from "./ui_logger";
import { createWsClient } from "./ws";

/** Applies at most one payload per frame and every 100 ms. */
const MIN_APPLY_INTERVAL_MS = 100;

let started = false;
let pending: unknown = null;
let frameQueued = false;
let lastAppliedAtMs = 0;

function apply(payload: unknown): void {
  let adapted: ReturnType<typeof adaptServerPayload>;
  try {
    adapted = adaptServerPayload(payload);
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    const kind =
      error instanceof ServerPayloadBuildError
        ? "server_build_failed"
        : "invalid_payload";
    // Once per distinct problem: a broken feed repeats it every frame.
    const previous = payloadError.peek();
    if (previous?.kind !== kind || previous.detail !== detail) {
      uiLogger.warn("Rejected a live payload", error);
      payloadError.value = { kind, detail };
    }
    return;
  }
  batch(() => {
    payloadError.value = null;
    sensors.value = adapted.sensors;
    spectra.value = mergeSpectra(spectra.value, adapted.spectra);
    speedMps.value = adapted.speed_mps;
    rotationalSpeeds.value = adapted.rotational_speeds;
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
  const ws = createWsClient({ url: `${protocol}//${window.location.host}/ws` });
  effect(() => {
    wsState.value = ws.uiState.value;
  });
  effect(() => {
    const payload = ws.latestPayload.value;
    if (payload !== null) {
      receive(payload);
    }
  });
  const sendSelection = createSelectionSender((sensorId) =>
    ws.send({ sensor_id: sensorId }),
  );
  const reportClock = createClockReporter();
  effect(() => {
    const state = wsState.value;
    const ready = state === "connected" || state === "no_data";
    reportClock(ready);
    sendSelection(ready, selectedSensorId.value);
  });
  ws.connect();
}
