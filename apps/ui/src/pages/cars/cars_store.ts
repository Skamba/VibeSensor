import { computed, effect, signal } from "@preact/signals";

import {
  addSettingsCar,
  deleteSettingsCar,
  setActiveSettingsCar,
  updateSettingsCar,
} from "../../api/settings";
import type { CarUpsertRequest } from "../../api/types";
import {
  activeView,
  requestConfirmation,
  settingsTab,
  showError,
} from "../../app_store";
import { hasTireSize } from "../../car_references";
import { t } from "../../i18n";
import { analysisTuning, applyCars, carSettings } from "../../settings_store";

/** The car just created by the wizard, highlighted until the user moves on. */
export const highlighted = signal<{ carId: string; carName: string } | null>(
  null,
);

const carTabVisible = computed(
  () => activeView.value === "settingsView" && settingsTab.value === "carTab",
);

effect(() => {
  if (!carTabVisible.value) {
    highlighted.value = null;
  }
});

let mutationInFlight = false;

/**
 * Runs one car mutation at a time; overlapping requests are ignored. False
 * when it did not happen; a failure shows as the *failureKey* message.
 */
async function mutate(
  failureKey: string,
  run: () => Promise<void>,
): Promise<boolean> {
  if (mutationInFlight) {
    return false;
  }
  mutationInFlight = true;
  try {
    await run();
    return true;
  } catch {
    showError(t(failureKey));
    return false;
  } finally {
    mutationInFlight = false;
  }
}

function findCar(carId: string) {
  return carSettings.cars.value.find((car) => car.id === carId) ?? null;
}

/** Creates the car from the wizard and makes it active; false when that failed. */
export async function createAndActivateCar(
  car: CarUpsertRequest,
): Promise<boolean> {
  let carId = "";
  const created = await mutate("settings.car.create_failed", async () => {
    const saved = await addSettingsCar({
      ...car,
      // Only the tuning carries over; the new car's references are its own.
      aspects: { ...analysisTuning.value, ...car.aspects },
    });
    applyCars(saved);
    const newCar = saved.cars.at(-1);
    if (!newCar) {
      throw new Error("Car creation response did not include a created car.");
    }
    carId = newCar.id;
  });
  return (
    created &&
    (await mutate("settings.car.activate_failed", async () => {
      applyCars(await setActiveSettingsCar(carId));
      highlighted.value = { carId, carName: findCar(carId)?.name ?? "" };
    }))
  );
}

export async function activateCar(carId: string): Promise<void> {
  const car = findCar(carId);
  if (!car) {
    return;
  }
  if (!hasTireSize(car)) {
    showError(t("settings.car.activate_incomplete"));
    return;
  }
  await mutate("settings.car.activate_failed", async () => {
    applyCars(await setActiveSettingsCar(carId));
    highlighted.value = null;
  });
}

/**
 * Saves the editor's *changes*; false when that failed. The server marks each
 * changed value user-confirmed.
 */
export function saveCarEdits(
  carId: string,
  changes: CarUpsertRequest,
): Promise<boolean> {
  return mutate("settings.car.update_failed", async () => {
    applyCars(await updateSettingsCar(carId, changes));
    highlighted.value = null;
  });
}

export async function deleteCar(carId: string): Promise<void> {
  const name = findCar(carId)?.name ?? "";
  if (
    !(await requestConfirmation(t("settings.car.delete_confirm", { name })))
  ) {
    return;
  }
  await mutate("settings.car.delete_failed", async () => {
    applyCars(await deleteSettingsCar(carId));
    highlighted.value = null;
  });
}
