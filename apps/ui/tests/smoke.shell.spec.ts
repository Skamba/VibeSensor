import type { Page } from "@playwright/test";

import type {
  AnalysisSettingsPayload,
  CarsPayload,
  LanguagePayload,
  SpeedSourcePayload,
} from "../src/api/types";
import { defaultAnalysisSettings } from "../src/constants";
import {
  ACTIVE_CAR_SETTINGS,
  bootLiveDashboard,
  expect,
  fulfillJson,
  openAnalysisTab,
  requestPath,
  test,
} from "./smoke.helpers";

test.describe.configure({ timeout: 20_000 });

test("journey: tabs follow the keyboard and the status pills stay in the header", async ({
  page,
}) => {
  await bootLiveDashboard(page, {
    fakeWebSocket: { payload: { sensors: [], spectra: { sensors: {} } } },
  });
  const liveTab = page.locator("#tab-dashboard");
  await expect(liveTab).toHaveAttribute("aria-selected", "true");
  await expect(page.locator("#linkState")).toHaveText("Connected");
  await expect(page.locator("#shellLiveStatus")).toBeVisible();

  await liveTab.focus();
  await page.keyboard.press("ArrowRight");
  const historyTab = page.locator("#tab-history");
  await expect(historyTab).toBeFocused();
  await expect(historyTab).toHaveAttribute("aria-selected", "true");
  await expect(page.locator("#historyView")).toBeVisible();
  await expect(page.locator("#linkState")).toBeVisible();

  await page.keyboard.press("End");
  await expect(page.locator("#tab-settings")).toBeFocused();
  await expect(page.locator("#settingsView")).toBeVisible();
  await page.keyboard.press("Home");
  await expect(liveTab).toBeFocused();
  await expect(page.locator("#dashboardView")).toBeVisible();

  // Settings lists the daily tabs first; maintenance sits under Advanced.
  await page.locator("#tab-settings").click();
  await expect(page.locator("[data-settings-tab]")).toHaveText([
    "Car",
    "Speed Source",
    "Sensors",
    "General",
    "Advanced",
  ]);
  const carTab = page.locator('[data-settings-tab="carTab"]');
  await carTab.focus();
  await page.keyboard.press("ArrowLeft");
  const advancedTab = page.locator('[data-settings-tab="advancedTab"]');
  await expect(advancedTab).toBeFocused();
  await expect(page.locator("#carTab")).toBeHidden();
  await expect(page.locator("[data-settings-subtab]")).toHaveText([
    "System Update",
    "Analysis",
    "ESP Flash",
  ]);
  await expect(page.locator("#updateTab")).toBeVisible();
  // Advanced reopens on the maintenance page that was open last.
  await page.locator('[data-settings-subtab="espFlashTab"]').click();
  await expect(page.locator("#espFlashTab")).toBeVisible();
  await page.keyboard.press("ArrowLeft");
  await expect(
    page.locator('[data-settings-subtab="analysisTab"]'),
  ).toBeFocused();
  await expect(page.locator("#analysisTab")).toBeVisible();
  await carTab.click();
  await advancedTab.click();
  await expect(page.locator("#analysisTab")).toBeVisible();
  await expect(page.locator("#updateTab")).toBeHidden();
});

test("journey: a settings tab that fails to load shows the failure inside it and the rest of Settings opens", async ({
  page,
}) => {
  let speedSourceFailures = 0;
  const startupLoad = page.waitForResponse((response) =>
    response.url().endsWith("/api/settings/speed-source"),
  );
  await bootLiveDashboard(page, {
    settingsHandler: async (route) => {
      const path = requestPath(route);
      if (path === "/api/settings/speed-source" && speedSourceFailures > 0) {
        speedSourceFailures -= 1;
        await route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({ detail: "settings store locked" }),
        });
        return;
      }
      if (path.startsWith("/api/settings/cars")) {
        await fulfillJson<CarsPayload>(route, {
          cars: [],
          active_car_id: null,
        });
        return;
      }
      if (path === "/api/settings/speed-source") {
        await fulfillJson<SpeedSourcePayload>(route, {
          speed_source: "gps",
          manual_speed_kph: null,
          stale_timeout_s: 10,
        });
        return;
      }
      await route.fallback();
    },
  });
  // Let the dashboard's startup load succeed, then fail the Settings load.
  await startupLoad;
  speedSourceFailures = 1;
  await page.locator("#tab-settings").click();
  await expect(page.locator("#settingsView")).toBeVisible();

  await page.locator('[data-settings-tab="speedSourceTab"]').click();
  const failure = page.locator("#speedSourceLoadFailed");
  await expect(failure).toContainText("These settings could not be loaded");
  await expect(failure).toContainText("settings store locked");
  await expect(page.locator("#saveSpeedSourceBtn")).toHaveCount(0);

  // Retrying loads the tab.
  await failure.getByRole("button", { name: "Try again" }).click();
  await expect(page.locator("#speedSourceLoadFailed")).toHaveCount(0);
  await expect(page.locator("#saveSpeedSourceBtn")).toBeVisible();
});

test("journey: Update and ESP Flash stay reachable when the analysis settings fail to load", async ({
  page,
}) => {
  await bootLiveDashboard(page, {
    settingsHandler: async (route) => {
      if (requestPath(route) === "/api/settings/analysis") {
        await route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({ detail: "analysis store locked" }),
        });
        return;
      }
      await route.fallback();
    },
  });
  await page.locator("#tab-settings").click();
  await expect(page.locator("#settingsView")).toBeVisible();
  await page.locator('[data-settings-tab="advancedTab"]').click();
  await page.locator('[data-settings-subtab="updateTab"]').click();
  await expect(page.locator("#updateTab")).toBeVisible();
  await expect(page.locator("#updateStartBtn")).toBeVisible();
  await page.locator('[data-settings-subtab="espFlashTab"]').click();
  await expect(page.locator("#espFlashTab")).toBeVisible();

  await page.locator('[data-settings-subtab="analysisTab"]').click();
  await expect(page.locator("#analysisLoadFailed")).toContainText(
    "analysis store locked",
  );
  await expect(page.locator("#saveAnalysisBtn")).toHaveCount(0);
});

/** Where keyboard focus is: inside the open dialog, on the page behind it, or nowhere. */
function focusPlace(page: Page): Promise<string> {
  return page.evaluate(() => {
    const element = document.activeElement;
    if (!element || element === document.body) {
      return "none";
    }
    return element.closest('[aria-modal="true"]')
      ? "dialog"
      : `page:${element.id || element.tagName}`;
  });
}

test("journey: a confirmation keeps the keyboard inside it and hands focus back", async ({
  page,
}) => {
  await bootLiveDashboard(page, {
    settingsHandler: async (route) => {
      const path = requestPath(route);
      if (path.startsWith("/api/settings/cars")) {
        await fulfillJson<CarsPayload>(route, ACTIVE_CAR_SETTINGS);
        return;
      }
      if (path === "/api/settings/analysis") {
        await fulfillJson<AnalysisSettingsPayload>(route, {
          ...defaultAnalysisSettings,
          default_axle_for_speed: "average",
        });
        return;
      }
      await route.fallback();
    },
  });
  await openAnalysisTab(page);
  const reset = page.locator("#resetAnalysisBtn");
  await reset.click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog.getByRole("button", { name: "Confirm" })).toBeFocused();

  // Tabbing either way never reaches the page behind the dialog.
  const places: string[] = [];
  for (const key of ["Shift+Tab", "Shift+Tab", "Shift+Tab", "Tab", "Tab"]) {
    await page.keyboard.press(key);
    places.push(await focusPlace(page));
  }
  expect(places.filter((place) => place.startsWith("page:"))).toEqual([]);

  // Escape cancels, and focus returns to the button that asked.
  await dialog.getByRole("button", { name: "Cancel" }).focus();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(reset).toBeFocused();

  // So does a choice made with the keyboard.
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("button", { name: "Confirm" })).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(dialog).toHaveCount(0);
  await expect(reset).toBeFocused();
});

test("journey: back on the page, a quiet live link reconnects once, not again while connecting", async ({
  page,
}) => {
  await page.clock.install();
  await bootLiveDashboard(page, {
    fakeWebSocket: { payload: { sensors: [], spectra: { sensors: {} } } },
  });
  const link = page.locator("#linkState");
  await expect(link).toHaveText("Connected");

  // The phone slept: no message for a while, the socket may be dead. Coming
  // back reconnects at once; a second visibility event while that new socket
  // is still connecting keeps it.
  await page.clock.fastForward(5_000);
  const sockets = await page.evaluate(() => {
    document.dispatchEvent(new Event("visibilitychange"));
    document.dispatchEvent(new Event("visibilitychange"));
    return (window as unknown as { liveSocketCount: number }).liveSocketCount;
  });
  expect(sockets).toBe(2);
  await expect(link).toHaveText("Connected");
});

test("journey: the first-load hotspot hint stays dismissed after a reload", async ({
  page,
}) => {
  await bootLiveDashboard(page, {
    fakeWebSocket: { payload: { sensors: [], spectra: { sensors: {} } } },
  });
  const hint = page.locator("#hotspotHint");
  await expect(hint).toContainText("no internet");
  await hint.getByRole("button", { name: "Got it" }).click();
  await expect(hint).toHaveCount(0);

  await page.reload();
  await expect(page.locator("#tab-dashboard")).toBeVisible();
  await expect(hint).toHaveCount(0);
});

test.describe("on a phone in Dutch", () => {
  test.use({
    viewport: { width: 390, height: 844 },
    hasTouch: true,
    isMobile: true,
  });

  test("journey: the header fits the screen on Live, History and Settings", async ({
    page,
  }) => {
    await bootLiveDashboard(page, {
      fakeWebSocket: { payload: { sensors: [], spectra: { sensors: {} } } },
      settingsHandler: async (route) => {
        const path = requestPath(route);
        if (path === "/api/settings/language") {
          await fulfillJson<LanguagePayload>(route, { language: "nl" });
          return;
        }
        if (path.startsWith("/api/settings/cars")) {
          await fulfillJson<CarsPayload>(route, {
            cars: [],
            active_car_id: null,
          });
          return;
        }
        await route.fallback();
      },
    });
    await expect(page.locator("#tab-history")).toHaveText("Geschiedenis");
    // The tab row's accessible name is Dutch as well.
    await expect(page.getByRole("tablist", { name: "Hoofdmenu" })).toHaveCount(
      1,
    );
    const overflow = () =>
      page.evaluate(() => {
        const width = document.documentElement.clientWidth;
        return {
          page: document.documentElement.scrollWidth - width,
          // Every header control stays fully on screen (no sideways-scrolled tabs).
          header: [
            ...document.querySelectorAll(
              ".site-header button, .site-header select, .site-header .pill",
            ),
          ]
            .map((element) => element.getBoundingClientRect())
            .filter((box) => box.width > 0)
            .some((box) => box.left < 0 || box.right > width),
        };
      });
    for (const tab of ["#tab-dashboard", "#tab-history", "#tab-settings"]) {
      await page.locator(tab).click();
      await expect(page.locator(tab)).toHaveAttribute("aria-selected", "true");
      expect(await overflow()).toEqual({ page: 0, header: false });
    }
    // The Dutch Settings tabs are too long for one row: they wrap, all on screen.
    const settingsTabs = page.locator(".settings-tabs [role='tab']");
    await expect(settingsTabs.last()).toHaveText("Geavanceerd");
    for (const tab of await settingsTabs.all()) {
      await expect(tab).toBeInViewport({ ratio: 1 });
    }
  });

  test("journey: on a 320 px phone the tabs share one row and no label breaks inside a word", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 320, height: 700 });
    await bootLiveDashboard(page, {
      fakeWebSocket: { payload: { sensors: [], spectra: { sensors: {} } } },
      settingsHandler: async (route) => {
        if (requestPath(route) === "/api/settings/language") {
          await fulfillJson<LanguagePayload>(route, { language: "nl" });
          return;
        }
        await route.fallback();
      },
    });
    await expect(page.locator("#tab-history")).toHaveText("Geschiedenis");
    const labels = await page.locator(".menu-btn span").evaluateAll((spans) =>
      spans.map((span) => {
        const box = span.getBoundingClientRect();
        return {
          lines:
            box.height / Number.parseFloat(getComputedStyle(span).lineHeight),
          top: Math.round(box.top),
        };
      }),
    );
    expect(labels).toHaveLength(3);
    for (const label of labels) {
      expect(label.lines).toBeCloseTo(1, 0);
      expect(label.top).toBe(labels[0].top);
    }
  });
});
