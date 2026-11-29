import { batch, computed, signal } from "@preact/signals";

import {
  identifySensor,
  removeSensor,
  setSensorLocation,
} from "../../api/sensors";
import {
  errorMessage,
  navigate,
  requestConfirmation,
  showError,
} from "../../app_store";
import { t } from "../../i18n";
import { sensors, locationOf, syncSelection } from "../../live_store";
import { type Choice, placementModel, placesOnTap } from "./placement_model";

/** Sensors whose firmware is older than the build this Pi flashes. */
export const outdatedFirmwareCount = computed(
  () =>
    sensors.value.filter((sensor) => sensor.firmware_status === "outdated")
      .length,
);

/** Sensor firmware is updated over USB on Settings > Advanced > ESP Flash. */
export function openFirmwareUpdate(): void {
  navigate("settingsView", "espFlashTab");
}

/** Which sensor the owner is placing (see `Choice`). */
const choice = signal<Choice>(undefined);
/** A location change is on its way to the server. */
export const placing = signal(false);

export const placement = computed(() =>
  placementModel(sensors.value, locationOf, choice.value),
);

export function select(sensorId: string | null): void {
  choice.value = sensorId;
}

async function setLocation(
  sensorId: string,
  locationCode: string,
): Promise<boolean> {
  try {
    await setSensorLocation(sensorId, locationCode);
  } catch (error) {
    showError(errorMessage(error, t("actions.set_location_failed")));
    return false;
  }
  sensors.value = sensors.value.map((sensor) =>
    sensor.id === sensorId
      ? { ...sensor, location_code: locationCode }
      : sensor,
  );
  return true;
}

/**
 * A tap on a spot (see `placesOnTap`). Placing moves on to the next sensor to
 * place; a sensor already there becomes unplaced, as a location holds one
 * sensor. Tapping the selected sensor's own spot closes the selection.
 */
export async function tapSpot(code: string): Promise<void> {
  const model = placement.value;
  const { selected } = model;
  const occupant = model.byCode.get(code);
  if (placing.value) {
    return;
  }
  if (!selected || !placesOnTap(model, occupant)) {
    choice.value =
      occupant && occupant.id !== selected?.id ? occupant.id : null;
    return;
  }
  placing.value = true;
  try {
    if (occupant && !(await setLocation(occupant.id, ""))) {
      return;
    }
    if (await setLocation(selected.id, code)) {
      choice.value = undefined;
    }
  } finally {
    placing.value = false;
  }
}

/** Clears the sensor's location; it stays selected so it can go elsewhere. */
export async function unplace(sensorId: string): Promise<void> {
  if (placing.value) {
    return;
  }
  placing.value = true;
  try {
    if (await setLocation(sensorId, "")) {
      choice.value = sensorId;
    }
  } finally {
    placing.value = false;
  }
}

export async function identify(sensorId: string): Promise<void> {
  try {
    await identifySensor(sensorId);
  } catch (error) {
    showError(errorMessage(error, t("actions.identify_failed")));
  }
}

export async function remove(sensorId: string): Promise<void> {
  if (
    !(await requestConfirmation(
      t("actions.remove_sensor_confirm", { id: sensorId }),
    ))
  ) {
    return;
  }
  try {
    await removeSensor(sensorId);
  } catch (error) {
    showError(errorMessage(error, t("actions.remove_sensor_failed")));
    return;
  }
  batch(() => {
    sensors.value = sensors.value.filter((sensor) => sensor.id !== sensorId);
    syncSelection();
  });
}
