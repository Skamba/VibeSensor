import { batch, computed, effect, signal, untracked } from "@preact/signals";

import { lang } from "../../i18n";
import {
  hasReceivedPayload,
  labelOf,
  payloadError,
  rotationalSpeeds,
  sensors,
  spectra,
  speedMps,
  wsState,
} from "../../live_store";
import {
  activeCar,
  carSelection,
  speedSettings,
  speedStatus,
} from "../../settings_store";
import { gpsReceiverMissing } from "../../speed_source";
import { createSpectrumChart } from "./spectrum_chart";
import { EMPTY_FRAME, prepareFrame } from "./spectrum_frame";
import {
  bandStatus,
  focusMarker,
  inspect,
  orderBands,
  overlayMessage,
} from "./spectrum_model";

const frame = signal(EMPTY_FRAME);
export const traces = computed(() => frame.value.entries);
/** The trace the user isolated; null shows all. */
export const pinnedId = signal<string | null>(null);
const cursor = signal<number | null>(null);
const bandsRequested = signal(false);

/** A sensor's name on Live, by sensor id; null for one the page does not know. */
const sensorName = (sensorId: string): string | null => {
  const sensor = sensors.value.find(({ id }) => id === sensorId);
  return sensor ? labelOf(sensor) : null;
};

const chartBands = computed(() =>
  orderBands(
    rotationalSpeeds.value,
    activeCar.value?.fuel_type ?? null,
    sensorName,
  ),
);
export const hasBands = computed(
  () => chartBands.value.length > 0 && traces.value.length > 0,
);
/** Which order families can be drawn, or why none are. */
export const bandCoverage = computed(() => {
  const selection = carSelection.value.kind;
  return bandStatus({
    carActive: selection !== "no_cars" && selection !== "no_active_car",
    fuelType: activeCar.value?.fuel_type ?? null,
    speeds: rotationalSpeeds.value,
    speedMps: speedMps.value,
    gpsReceiverMissing: gpsReceiverMissing(
      speedSettings.source.value,
      speedStatus.value,
    ),
  });
});
export const bandsVisible = computed(
  () => bandsRequested.value && hasBands.value,
);
effect(() => {
  if (!hasBands.value) {
    bandsRequested.value = false;
  }
});

/** The inspector line, and the bands at the frequency it is about. */
export const inspector = computed(() =>
  inspect(frame.value, chartBands.value, pinnedId.value, cursor.value),
);

export const overlay = computed(() =>
  overlayMessage({
    payloadError: payloadError.value,
    hasReceivedPayload: hasReceivedPayload.value,
    wsState: wsState.value,
    hasData: traces.value.length > 0,
  }),
);

export function toggleBands(): void {
  bandsRequested.value = hasBands.value && !bandsRequested.value;
}

export function selectTrace(id: string): void {
  pinnedId.value = pinnedId.value === id ? null : id;
}

/** Creates the chart in `host` and keeps it in sync until disposed. */
export function mountSpectrum(
  host: HTMLElement,
  wrap: HTMLElement,
): () => void {
  const chart = createSpectrumChart(host, wrap, {
    isolatedId: () => pinnedId.peek(),
    bands: () => (bandsVisible.peek() ? chartBands.peek() : []),
    focusMarker: () => focusMarker(frame.peek(), pinnedId.peek()),
    live: () => wsState.peek() === "connected",
    onCursor: (index) => {
      cursor.value = index;
    },
  });
  const stopFrames = effect(() => {
    const { sensors: bySensor } = spectra.value;
    untracked(() => {
      const next = prepareFrame(sensors.value, bySensor, labelOf);
      batch(() => {
        frame.value = next;
        if (!next.entries.some(({ id }) => id === pinnedId.value)) {
          pinnedId.value = null;
        }
      });
      chart.show(next);
    });
  });
  const stopDecorations = effect(() => {
    void pinnedId.value;
    void bandsVisible.value;
    void chartBands.value;
    void lang.value;
    chart.redraw();
  });
  return () => {
    stopFrames();
    stopDecorations();
    chart.dispose();
  };
}
