import type { CarRecord } from "./api/types";

/** Pure car-selection derivations shared by the car, analysis, and live pages. */

export type CarSelectionState =
  | { kind: "loading" }
  | { kind: "no_cars" }
  | { kind: "no_active_car" }
  | { kind: "active"; car: CarRecord };

export function deriveCarSelection(
  cars: readonly CarRecord[],
  activeCarId: string | null,
  loaded: boolean,
): CarSelectionState {
  if (!loaded) {
    return { kind: "loading" };
  }
  if (!cars.length) {
    return { kind: "no_cars" };
  }
  const car = activeCarId
    ? cars.find((entry) => entry.id === activeCarId)
    : null;
  return car ? { kind: "active", car } : { kind: "no_active_car" };
}

/** Whether the car can record: tire size is the minimum, its ratios are optional. */
export function hasTireSize(car: CarRecord): boolean {
  const { tire_width_mm, tire_aspect_pct, rim_in } = car.aspects ?? {};
  return [tire_width_mm, tire_aspect_pct, rim_in].every(
    (value) => typeof value === "number" && value > 0,
  );
}
