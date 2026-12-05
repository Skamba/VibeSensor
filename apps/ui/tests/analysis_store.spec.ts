import { describe, expect, test, vi } from "vitest";

import type { AnalysisSettingsPayload, CarRecord } from "../src/api/types";
import { defaultAnalysisSettings } from "../src/constants";
import { createDeferred } from "./deferred_test_helpers";
import { json, route, stubFetch } from "./fetch_stub";

const server = stubFetch();

/** A complete car whose speed uncertainty tells the cars apart. */
function car(id: string, speedUncertaintyPct: number): CarRecord {
  return {
    id,
    name: id.toUpperCase(),
    type: "sedan",
    aspects: {
      tire_width_mm: 225,
      tire_aspect_pct: 45,
      rim_in: 18,
      speed_uncertainty_pct: speedUncertaintyPct,
    },
  };
}

const CARS = [car("a", 3), car("b", 1), car("c", 4)];

/** What the server answers for the active car's analysis settings. */
function analysisOf(carId: string): AnalysisSettingsPayload {
  const aspects = CARS.find((entry) => entry.id === carId)?.aspects ?? {};
  return {
    ...defaultAnalysisSettings,
    default_axle_for_speed: "rear",
    speed_uncertainty_pct: Number(aspects.speed_uncertainty_pct),
  };
}

/** Fresh stores (they keep their state at module level), car A active and Settings open. */
async function openSettingsWithCarA() {
  vi.resetModules();
  const settings = await import("../src/settings_store");
  const app = await import("../src/app_store");
  const analysis = await import("../src/pages/analysis/analysis_store");
  settings.applyCars({ cars: CARS, active_car_id: "a" });
  app.navigate("settingsView", "analysisTab");
  await vi.waitFor(() => expect(app.activeView.value).toBe("settingsView"));
  const activate = (carId: string) =>
    settings.applyCars({ cars: CARS, active_car_id: carId });
  return { analysis, activate, app };
}

describe("analysis store", () => {
  test("a failed load still opens Settings and shows the failure in the tab until a retry loads it", async () => {
    let failing = true;
    server.use(
      route("GET /api/settings/analysis", () =>
        failing
          ? json({ detail: "analysis store locked" }, { status: 500 })
          : json(analysisOf("a")),
      ),
      // The shell's speed status poll is not part of this test.
      route(
        "GET /api/settings/speed-source/status",
        () => new Promise(() => {}),
      ),
    );
    const { analysis, app } = await openSettingsWithCarA();
    expect(app.activeView.value).toBe("settingsView");
    expect(analysis.loadFailure.value).toBe("analysis store locked");

    failing = false;
    await analysis.retryLoad();
    expect(analysis.loadFailure.value).toBeNull();
    expect(analysis.drafts.value.speed_uncertainty_pct).toBe("3");
  });

  test("switching the active car shows and saves that car's tuning", async () => {
    let active = "a";
    const saved: unknown[] = [];
    server.use(
      route("GET /api/settings/analysis", () => json(analysisOf(active))),
      route("PUT /api/settings/analysis", async (request) => {
        saved.push(await request.json());
        return json(analysisOf(active));
      }),
      // The shell's speed status poll is not part of this test.
      route(
        "GET /api/settings/speed-source/status",
        () => new Promise(() => {}),
      ),
    );
    const { analysis, activate } = await openSettingsWithCarA();
    expect(analysis.drafts.value.speed_uncertainty_pct).toBe("3");

    active = "b";
    activate("b");
    await vi.waitFor(() =>
      expect(analysis.drafts.value.speed_uncertainty_pct).toBe("1"),
    );
    await analysis.saveAnalysis();
    expect(saved).toEqual([
      expect.objectContaining({ speed_uncertainty_pct: 1 }),
    ]);
  });

  test("an answer for an earlier car that lands after a newer switch is dropped", async () => {
    const forB = createDeferred<Response>();
    let active = "a";
    server.use(
      route("GET /api/settings/analysis", () =>
        active === "b" ? forB.promise : json(analysisOf(active)),
      ),
      route(
        "GET /api/settings/speed-source/status",
        () => new Promise(() => {}),
      ),
    );
    const { analysis, activate } = await openSettingsWithCarA();

    active = "b";
    activate("b");
    active = "c";
    activate("c");
    await vi.waitFor(() =>
      expect(analysis.drafts.value.speed_uncertainty_pct).toBe("4"),
    );
    forB.resolve(json(analysisOf("b")));
    await forB.promise;
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(analysis.drafts.value.speed_uncertainty_pct).toBe("4");
  });
});
