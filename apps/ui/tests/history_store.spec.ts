import { afterEach, describe, expect, test, vi } from "vitest";

import type { HistoryEntry } from "../src/api/types";
import { createDeferred } from "./deferred_test_helpers";
import { json, route, stubFetch } from "./fetch_stub";
import { makeHistoryInsightsPayload } from "./history_payload_test_support";

type HistoryStore = typeof import("../src/pages/history/history_store");
type I18n = typeof import("../src/i18n");

const server = stubFetch();

function run(runId: string): HistoryEntry {
  return {
    run_id: runId,
    status: "complete",
    start_time_utc: "2026-01-01T00:00:00Z",
    start_time_unverified: false,
    interrupted: false,
    created_at: "2026-01-01T00:00:00Z",
  };
}

/** Fresh store and i18n modules: both keep their state at module level. */
async function loadStore(): Promise<{ store: HistoryStore; i18n: I18n }> {
  vi.resetModules();
  const i18n = await import("../src/i18n");
  const store = await import("../src/pages/history/history_store");
  return { store, i18n };
}

/**
 * Answers each run's diagnosis in the language it was asked in; a Dutch one
 * only once `dutch` resolves.
 */
function serveInsights(
  runIds: readonly string[],
  dutch: Promise<void> = Promise.resolve(),
): string[] {
  const asked: string[] = [];
  for (const runId of runIds) {
    server.use(
      route(`GET /api/history/${runId}/insights`, async (request) => {
        const lang = new URL(request.url).searchParams.get("lang") ?? "en";
        asked.push(`${runId}:${lang}`);
        if (lang === "nl") {
          await dutch;
        }
        return json(makeHistoryInsightsPayload({ run_id: runId, lang }));
      }),
    );
  }
  return asked;
}

describe("history store", () => {
  afterEach(async () => {
    const { setLanguage } = await import("../src/i18n");
    await setLanguage("en");
  });

  test("an older run list that answers last never brings back a deleted run", async () => {
    serveInsights(["run-1", "run-2"]);
    const lists = [
      createDeferred<Response>(),
      createDeferred<Response>(),
      createDeferred<Response>(),
    ];
    let listLoads = 0;
    server.use(
      route("GET /api/history", () => lists[listLoads++].promise),
      route("DELETE /api/history/run-2", () =>
        json({ run_id: "run-2", status: "deleted" }),
      ),
    );
    const { store } = await loadStore();
    const first = store.refreshHistory();
    lists[0].resolve(json({ runs: [run("run-1"), run("run-2")] }));
    await first;
    expect(store.runs.value.map((entry) => entry.run_id)).toEqual([
      "run-1",
      "run-2",
    ]);

    // Refresh is tapped, then run-2 is deleted before that list arrives.
    const refresh = store.refreshHistory();
    const app = await import("../src/app_store");
    const deleting = store.deleteRun("run-2", "Run 2");
    app.settleConfirmation(true);
    await vi.waitFor(() => expect(listLoads).toBe(3));
    lists[2].resolve(json({ runs: [run("run-1")] }));
    await deleting;
    lists[1].resolve(json({ runs: [run("run-1"), run("run-2")] }));
    await refresh;

    expect(store.runs.value.map((entry) => entry.run_id)).toEqual(["run-1"]);
  });

  test("a run list that fails to load says so, and the next visit loads it again", async () => {
    let listLoads = 0;
    server.use(
      route("GET /api/history", () => {
        listLoads += 1;
        return listLoads === 1
          ? json({ detail: "database busy" }, { status: 503 })
          : json({ runs: [run("run-1")] });
      }),
    );
    serveInsights(["run-1"]);
    const { store } = await loadStore();
    const app = await import("../src/app_store");

    app.navigate("historyView");
    await vi.waitFor(() => expect(app.activeView.value).toBe("historyView"));
    expect(store.listError.value).toBe("database busy");
    expect(store.runs.value).toEqual([]);

    app.navigate("dashboardView");
    app.navigate("historyView");
    await vi.waitFor(() =>
      expect(store.runs.value.map((entry) => entry.run_id)).toEqual(["run-1"]),
    );
    expect(listLoads).toBe(2);
    expect(store.listError.value).toBeNull();

    // Once loaded, a visit does not reload.
    app.navigate("dashboardView");
    app.navigate("historyView");
    await vi.waitFor(() => expect(app.activeView.value).toBe("historyView"));
    expect(listLoads).toBe(2);
  });

  test("a list reload during a language switch still rewords every diagnosis", async () => {
    const ids = ["run-1", "run-2", "run-3", "run-4", "run-5", "run-6"];
    const dutch = createDeferred<void>();
    const asked = serveInsights(ids, dutch.promise);
    server.use(route("GET /api/history", () => json({ runs: ids.map(run) })));
    const { store, i18n } = await loadStore();
    await store.refreshHistory();
    await vi.waitFor(() => expect(asked).toHaveLength(6));

    // The switch rewords three diagnoses at a time; while the first three
    // load, a run finishes analysing (or Refresh is tapped).
    await i18n.setLanguage("nl");
    await vi.waitFor(() => expect(asked).toHaveLength(9));
    await store.refreshHistory();
    dutch.resolve();

    await vi.waitFor(() =>
      expect(
        ids.map((id) => store.details.value[id]?.summary?.lang ?? null),
      ).toEqual(ids.map(() => "nl")),
    );
  });

  test("a double-clicked PDF download sends one request until it ends", async () => {
    const pdf = createDeferred<Response>();
    let requests = 0;
    server.use(
      route("GET /api/history/run-1/report.pdf", () => {
        requests += 1;
        return requests === 1
          ? pdf.promise
          : json({ detail: "busy" }, { status: 503 });
      }),
    );
    const { store } = await loadStore();

    const first = store.downloadReport("run-1");
    const second = store.downloadReport("run-1");
    await second;
    expect(store.details.value["run-1"]?.pdfLoading).toBe(true);
    pdf.resolve(json({ detail: "report not ready" }, { status: 409 }));
    await first;
    expect(requests).toBe(1);
    expect(store.details.value["run-1"]).toMatchObject({
      pdfLoading: false,
      pdfError: "report not ready",
    });

    // Once it ended, the button works again.
    await store.downloadReport("run-1");
    expect(requests).toBe(2);
  });
});
