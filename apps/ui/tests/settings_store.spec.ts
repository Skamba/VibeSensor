import { expect, test } from "vitest";

import type { CarRecord } from "../src/api/types";
import { route, stubFetch } from "./fetch_stub";

const server = stubFetch();

test("the car selection tells loading, no cars, none active and active apart", async () => {
  // The store starts polling the live speed status; not part of this test.
  server.use(
    route("GET /api/settings/speed-source/status", () => new Promise(() => {})),
  );
  const { carSelection, carSettings } = await import("../src/settings_store");
  const car: CarRecord = {
    id: "car-1",
    name: "Demo Car",
    type: "Coupe",
    variant: null,
    aspects: {},
  };
  expect(carSelection.value).toEqual({ kind: "loading" });
  carSettings.carsLoaded.value = true;
  expect(carSelection.value).toEqual({ kind: "no_cars" });
  carSettings.cars.value = [car];
  expect(carSelection.value).toEqual({ kind: "no_active_car" });
  carSettings.activeCarId.value = "missing";
  expect(carSelection.value).toEqual({ kind: "no_active_car" });
  carSettings.activeCarId.value = car.id;
  expect(carSelection.value).toEqual({ kind: "active", car });
});
