import { batch, computed, signal } from "@preact/signals";

import { getSettingsCars } from "./api/settings";
import {
  getSettingsObdStatus,
  getSettingsSpeedSource,
  getSpeedSourceStatus,
} from "./api/speed_source";
import type {
  AnalysisSettingsPayload,
  CarRecord,
  CarsPayload,
  ObdStatusPayload,
  SpeedSourceKind,
  SpeedSourcePayload,
  SpeedSourceStatusPayload,
} from "./api/types";
import { activeView, isDemoMode, settingsTab } from "./app_store";
import { defaultAnalysisSettings } from "./constants";
import { poll } from "./poll";
import type { SpeedSourceSnapshot } from "./speed_source";

/**
 * Saved settings shared across pages: cars and the active car, the analysis
 * tuning, the speed source, and the live speed status.
 */

export const carSettings = {
  cars: signal<CarRecord[]>([]),
  activeCarId: signal<string | null>(null),
  carsLoaded: signal(false),
};

export type CarSelectionState =
  | { kind: "loading" }
  | { kind: "no_cars" }
  | { kind: "no_active_car" }
  | { kind: "active"; car: CarRecord };

export const carSelection = computed<CarSelectionState>(() => {
  const cars = carSettings.cars.value;
  if (!carSettings.carsLoaded.value) {
    return { kind: "loading" };
  }
  if (cars.length === 0) {
    return { kind: "no_cars" };
  }
  const car = cars.find(({ id }) => id === carSettings.activeCarId.value);
  return car ? { kind: "active", car } : { kind: "no_active_car" };
});

export const activeCar = computed(() =>
  carSelection.value.kind === "active" ? carSelection.value.car : null,
);

export function applyCars(payload: CarsPayload): void {
  batch(() => {
    carSettings.cars.value = payload.cars;
    carSettings.carsLoaded.value = true;
    const activeId = payload.active_car_id;
    carSettings.activeCarId.value =
      activeId && payload.cars.some((car) => car.id === activeId)
        ? activeId
        : null;
  });
}

export async function loadCars(): Promise<void> {
  applyCars(await getSettingsCars());
}

/** The user's say in how certain the analysis may be; car references have no defaults. */
export type AnalysisTuning = Pick<
  AnalysisSettingsPayload,
  | "speed_uncertainty_pct"
  | "tire_diameter_uncertainty_pct"
  | "final_drive_uncertainty_pct"
  | "gear_uncertainty_pct"
>;

export function tuningOf(settings: AnalysisTuning): AnalysisTuning {
  return {
    speed_uncertainty_pct: settings.speed_uncertainty_pct,
    tire_diameter_uncertainty_pct: settings.tire_diameter_uncertainty_pct,
    final_drive_uncertainty_pct: settings.final_drive_uncertainty_pct,
    gear_uncertainty_pct: settings.gear_uncertainty_pct,
  };
}

export const defaultAnalysisTuning = tuningOf(defaultAnalysisSettings);

export const analysisTuning = signal(defaultAnalysisTuning);

export const speedSettings = {
  source: signal<SpeedSourceKind>("gps"),
  manualSpeedKph: signal<number | null>(null),
  staleTimeoutS: signal<number | null>(null),
  obdDeviceMac: signal<string | null>(null),
  obdDeviceName: signal<string | null>(null),
  /** What the server reports is in use (for example a manual fallback). */
  resolvedSource: signal<SpeedSourceStatusPayload["speed_source"] | null>(null),
  gpsEffectiveSpeedKph: signal<number | null>(null),
};

export const speedSourceSnapshot = computed<SpeedSourceSnapshot>(() => ({
  speedSource: speedSettings.source.value,
  manualSpeedKph: speedSettings.manualSpeedKph.value,
  resolvedSpeedSource: speedSettings.resolvedSource.value,
}));

export const speedStatus = signal<SpeedSourceStatusPayload | null>(null);
export const obdStatus = signal<ObdStatusPayload | null>(null);
/** The last status poll failed: what `speedStatus` says may be out of date. */
export const speedStatusFailed = signal(false);
/** The adapter's status failed to load: `obdStatus` may be out of date. */
export const obdStatusFailed = signal(false);

export function applySpeedSource(
  payload: SpeedSourcePayload,
  options: { keepResolvedSource?: boolean } = {},
): void {
  batch(() => {
    speedSettings.source.value = payload.speed_source;
    speedSettings.manualSpeedKph.value = payload.manual_speed_kph;
    speedSettings.staleTimeoutS.value = payload.stale_timeout_s;
    speedSettings.obdDeviceMac.value = payload.obd_device_mac ?? null;
    speedSettings.obdDeviceName.value = payload.obd_device_name ?? null;
    if (!options.keepResolvedSource) {
      speedSettings.resolvedSource.value = null;
    }
  });
}

/** Loads the saved speed source without discarding the live resolved source. */
export async function loadSpeedSource(): Promise<void> {
  applySpeedSource(await getSettingsSpeedSource(), {
    keepResolvedSource: true,
  });
}

const speedTabVisible = computed(
  () =>
    activeView.value === "settingsView" &&
    settingsTab.value === "speedSourceTab",
);

// The dashboard readout and the speed page both follow the live status.
const statusPoll = poll({
  active: computed(
    () =>
      !isDemoMode() &&
      (activeView.value === "dashboardView" || speedTabVisible.value),
  ),
  intervalMs: (last) =>
    last?.status.connection_state === "connected" ? 2_000 : 10_000,
  load: async () => {
    const wantObd =
      speedTabVisible.peek() &&
      (speedSettings.source.peek() === "obd2" ||
        speedSettings.obdDeviceMac.peek() != null);
    // The adapter's status comes from Bluetooth and can fail or time out on
    // its own; the speed status is applied whatever it does.
    const [status, obd] = await Promise.allSettled([
      getSpeedSourceStatus(),
      wantObd ? getSettingsObdStatus() : Promise.resolve(null),
    ]);
    if (status.status === "rejected") {
      throw status.reason;
    }
    if (obd.status === "rejected") {
      console.warn("OBD status load failed", obd.reason);
    }
    return {
      status: status.value,
      obd: obd.status === "fulfilled" ? obd.value : null,
      obdFailed: obd.status === "rejected",
    };
  },
  onData: ({ status, obd, obdFailed }) => {
    batch(() => {
      speedStatus.value = status;
      speedStatusFailed.value = false;
      // A failed adapter status keeps the last one, flagged as out of date.
      if (!obdFailed) {
        obdStatus.value = obd;
      }
      obdStatusFailed.value = obdFailed;
      speedSettings.gpsEffectiveSpeedKph.value = status.effective_speed_kmh;
      speedSettings.resolvedSource.value = status.speed_source;
    });
  },
  onError: (error) => {
    console.warn("Speed status load failed", error);
    speedStatusFailed.value = true;
  },
});

export function refreshSpeedStatus(): Promise<void> {
  return statusPoll.refresh();
}
