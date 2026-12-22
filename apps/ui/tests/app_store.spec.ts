import { describe, expect, test, vi } from "vitest";

import { createDeferred } from "./deferred_test_helpers";
import { json, route, stubFetch } from "./fetch_stub";

const server = stubFetch();

type AppStore = typeof import("../src/app_store");

/** A fresh shell store: it keeps navigation and preferences at module level. */
async function loadStore(): Promise<AppStore> {
  vi.resetModules();
  return await import("../src/app_store");
}

/** Holds each PUT to `path` until the test answers it; records the bodies. */
function heldPuts(path: string) {
  const answers: Array<ReturnType<typeof createDeferred<Response>>> = [];
  const bodies: unknown[] = [];
  server.use(
    route(`PUT ${path}`, async (request) => {
      bodies.push(await request.json());
      const answer = createDeferred<Response>();
      answers.push(answer);
      return answer.promise;
    }),
  );
  return { answers, bodies };
}

describe("app store", () => {
  test("the latest navigation wins when an earlier view loads last", async () => {
    const app = await loadStore();
    const slow = createDeferred<void>();
    app.onViewEnter("historyView", () => slow.promise);
    app.onViewEnter("settingsView", async () => {});

    app.navigate("historyView");
    app.navigate("settingsView");
    await vi.waitFor(() => expect(app.activeView.value).toBe("settingsView"));
    slow.resolve();
    await slow.promise;
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(app.activeView.value).toBe("settingsView");
  });

  test.each(["en", "nl"] as const)(
    "a timed-out, unreadable or unreachable answer reads as %s catalog text",
    async (language) => {
      const app = await loadStore();
      const { apiJson } = await import("../src/api/http");
      const i18n = await import("../src/i18n");
      server.use(
        route("GET /api/health", () => new Promise<Response>(() => {})),
        route(
          "GET /api/history",
          () =>
            new Response("{not json", {
              status: 200,
              headers: { "content-type": "application/json" },
            }),
        ),
        // The phone left the hotspot: the browser rejects the fetch itself.
        route("GET /api/update/status", () =>
          Promise.reject(new TypeError("Failed to fetch")),
        ),
      );
      await i18n.setLanguage(language);
      try {
        const timedOut = await apiJson({
          route: "GET /api/health",
          timeoutMs: 5,
        }).catch((error: unknown) => error);
        expect(app.errorMessage(timedOut, "fallback")).toBe(
          i18n.t("status.request_timed_out"),
        );
        const garbled = await apiJson({ route: "GET /api/history" }).catch(
          (error: unknown) => error,
        );
        expect(app.errorMessage(garbled, "fallback")).toBe(
          i18n.t("status.invalid_response"),
        );
        const unreachable = await apiJson({
          route: "GET /api/update/status",
        }).catch((error: unknown) => error);
        expect(app.errorMessage(unreachable, "fallback")).toBe(
          i18n.t("status.network_error"),
        );
        expect(app.errorMessage(unreachable, "fallback")).toMatch(
          language === "nl"
            ? /^VibeSensor is niet bereikbaar/
            : /^VibeSensor could/,
        );
        const cancelled = new DOMException("Aborted", "AbortError");
        expect(app.errorMessage(cancelled, "fallback")).toBe(
          i18n.t("status.request_cancelled"),
        );
        // A server's own detail still reads as sent.
        expect(app.errorMessage(new Error("Storage is full"), "fallback")).toBe(
          "Storage is full",
        );
      } finally {
        await i18n.setLanguage("en");
      }
    },
  );

  test("a view whose loader rejects keeps the current view and shows the error", async () => {
    const app = await loadStore();
    let failing = true;
    app.onViewEnter("historyView", async () => {
      if (failing) {
        throw new Error("history store locked");
      }
    });
    app.navigate("historyView");
    await vi.waitFor(() =>
      expect(app.errorBanner.value).toBe("history store locked"),
    );
    expect(app.activeView.value).toBe("dashboardView");

    failing = false;
    app.navigate("historyView");
    await vi.waitFor(() => expect(app.activeView.value).toBe("historyView"));
  });

  test("a deep link to a tab opens it at the top; a plain view switch keeps the scroll", async () => {
    const app = await loadStore();
    const scrollTo = vi
      .spyOn(window, "scrollTo")
      .mockImplementation(() => undefined);
    try {
      app.onViewEnter("settingsView", async () => {});

      app.navigate("dashboardView");
      expect(app.activeView.value).toBe("dashboardView");
      app.navigate("settingsView");
      await vi.waitFor(() => expect(app.activeView.value).toBe("settingsView"));
      expect(scrollTo).not.toHaveBeenCalled();

      app.navigate("dashboardView");
      app.navigate("settingsView", "sensorsTab");
      await vi.waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 0 }));
      expect(app.settingsTab.value).toBe("sensorsTab");
    } finally {
      scrollTo.mockRestore();
    }
  });

  test("the last speed unit picked stays when an earlier save answers last", async () => {
    const { answers, bodies } = heldPuts("/api/settings/speed-unit");
    const app = await loadStore();
    const first = app.speedUnitPreference.save("mps");
    const second = app.speedUnitPreference.save("kmh");
    await vi.waitFor(() => expect(bodies).toHaveLength(2));

    answers[1].resolve(json({ speed_unit: "kmh" }));
    await second;
    answers[0].resolve(json({ speed_unit: "mps" }));
    await first;
    expect(bodies).toEqual([{ speed_unit: "mps" }, { speed_unit: "kmh" }]);
    expect((await import("../src/format")).speedUnit.value).toBe("kmh");
    expect(app.speedUnitPreference.selected.value).toBe("kmh");
  });

  test("an earlier speed-unit save failing late does not undo the later one", async () => {
    const { answers, bodies } = heldPuts("/api/settings/speed-unit");
    const app = await loadStore();
    const first = app.speedUnitPreference.save("mps");
    const second = app.speedUnitPreference.save("kmh");
    await vi.waitFor(() => expect(bodies).toHaveLength(2));

    answers[1].resolve(json({ speed_unit: "kmh" }));
    await second;
    answers[0].resolve(json({ detail: "settings locked" }, { status: 500 }));
    await first;
    expect(app.speedUnitPreference.selected.value).toBe("kmh");
    expect(app.speedUnitPreference.feedback.value).toBeNull();
  });

  test("the last language picked stays when an earlier save answers last", async () => {
    const { answers, bodies } = heldPuts("/api/settings/language");
    const app = await loadStore();
    const { lang } = await import("../src/i18n");
    const first = app.languagePreference.save("nl");
    const second = app.languagePreference.save("en");
    await vi.waitFor(() => expect(bodies).toHaveLength(2));

    answers[1].resolve(json({ language: "en" }));
    await second;
    answers[0].resolve(json({ language: "nl" }));
    await first;
    expect(lang.value).toBe("en");
    expect(app.languagePreference.selected.value).toBe("en");
  });

  test("the stored preferences loading after a save do not undo it", async () => {
    const stored = createDeferred<Response>();
    server.use(
      route("GET /api/settings/speed-unit", () => stored.promise),
      route("GET /api/settings/language", () => json({ language: "en" })),
      route("PUT /api/settings/speed-unit", () => json({ speed_unit: "mps" })),
    );
    const app = await loadStore();
    const loading = app.loadPreferences();
    await app.speedUnitPreference.save("mps");
    stored.resolve(json({ speed_unit: "kmh" }));
    await loading;
    expect((await import("../src/format")).speedUnit.value).toBe("mps");
  });
});
