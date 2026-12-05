import { describe, expect, test } from "vitest";

import type {
  HealthStatusPayload,
  UpdateStatusPayload,
} from "../src/api/types";
import {
  activeTransport,
  canStart,
  currentStatusRows,
  failureSummary,
  formatDuration,
  healthBadge,
  healthRows,
  internetBadge,
  internetRows,
  journeyStages,
  logPlaceholder,
  rootSideFix,
  startLabel,
  startReadiness,
  type UpdateView,
  usbSummary,
} from "../src/pages/update/update_model";
import {
  healthDegradationReasons,
  healthProcessingStates,
  healthSubsystemNames,
  healthSubsystemReasonCodes,
} from "../src/generated/health_codes";
import { setLanguage, t as activeT } from "../src/i18n";
import {
  createHealthyUpdateStatus,
  createIdleUpdateStatus,
  createUsbInternetStatus,
} from "./maintenance_payload_test_support";

function t(key: string, vars?: Record<string, unknown>): string {
  return vars && Object.keys(vars).length > 0
    ? `${key}:${JSON.stringify(vars)}`
    : key;
}

const USABLE_USB = createUsbInternetStatus({
  detected: true,
  usable: true,
  interface_name: "usb0",
  ipv4_addresses: ["192.168.42.17/24"],
  has_default_route: true,
  diagnostic: "USB internet ready",
});

const FAILED_USB_DOWNLOAD = createIdleUpdateStatus({
  state: "failed",
  phase: "downloading",
  transport: "usb_internet",
  uplink_interface: "usb0",
  issues: [
    {
      phase: "downloading",
      message: "GitHub release download timed out",
      detail: "Upstream connectivity dropped during fetch.",
    },
  ],
  started_at: 1,
  finished_at: 2,
  exit_code: 28,
});

function makeView(overrides: Partial<UpdateView> = {}): UpdateView {
  return {
    status: createIdleUpdateStatus(),
    health: createHealthyUpdateStatus(),
    internet: createUsbInternetStatus(),
    transportChoice: "wifi",
    ssid: "",
    ...overrides,
  };
}

function degradedHealth(): HealthStatusPayload {
  const healthy = createHealthyUpdateStatus();
  return {
    ...healthy,
    status: "degraded",
    degradation_reasons: [
      "persistence_write_error",
      "processing_state:degraded",
    ],
    persistence: { ...healthy.persistence, write_error: "disk full" },
  };
}

describe("update readiness", () => {
  test("Wi-Fi without an SSID is blocked", () => {
    const view = makeView();
    expect(activeTransport(view)).toBe("wifi");
    expect(canStart(view, t)).toBe(false);
    expect(startLabel(view, t)).toBe("settings.update.start");
    const readiness = startReadiness(view, t);
    expect(readiness.summary).toBe("settings.update.readiness.summary_blocked");
    expect(readiness.items).toContainEqual({
      label: "settings.update.readiness.item.connection",
      detail: "settings.update.readiness.item.connection_wifi_blocked",
      state: "blocked",
    });
    expect(canStart(makeView({ ssid: "Workshop" }), t)).toBe(true);
  });

  test("USB is only chosen while the uplink is usable", () => {
    expect(activeTransport(makeView({ transportChoice: "usb_internet" }))).toBe(
      "wifi",
    );
    const view = makeView({
      transportChoice: "usb_internet",
      internet: USABLE_USB,
    });
    expect(activeTransport(view)).toBe("usb_internet");
    expect(canStart(view, t)).toBe(true);
    expect(usbSummary(USABLE_USB, t)).toContain(
      "settings.update.transport.usb_summary_interface",
    );
  });

  test("a running job keeps its own transport", () => {
    const view = makeView({
      status: createIdleUpdateStatus({
        state: "running",
        transport: "usb_internet",
      }),
      transportChoice: "wifi",
    });
    expect(activeTransport(view)).toBe("usb_internet");
    expect(canStart(view, t)).toBe(false);
    expect(startReadiness(view, t).summary).toBe(
      "settings.update.readiness.summary_running",
    );
  });

  test("degraded background services warn but do not block a fresh update", () => {
    const view = makeView({ ssid: "Workshop", health: degradedHealth() });
    expect(canStart(view, t)).toBe(true);
    const readiness = startReadiness(view, t);
    expect(readiness.items.at(-1)).toEqual({
      label: "settings.update.readiness.item.health",
      detail: "settings.update.readiness.item.health_warning",
      state: "attention",
    });
    expect(readiness.summary).toBe(
      "settings.update.readiness.summary_ready_with_warning",
    );
    expect(readiness.stateLabel).toBe("maintenance.readiness.ready");
    expect(readiness.stateVariant).toBe("warn");
  });

  test("a health warning does not hide a missing hotspot SSID", () => {
    const view = makeView({ ssid: "  ", health: degradedHealth() });
    expect(canStart(view, t)).toBe(false);
    expect(startReadiness(view, t).summary).toBe(
      "settings.update.readiness.summary_blocked",
    );
  });

  test("the health warning reads in the UI language", async () => {
    const view = makeView({ ssid: "Workshop", health: degradedHealth() });
    try {
      await setLanguage("nl");
      const item = startReadiness(view, activeT).items.at(-1);
      expect(item?.label).toBe(
        activeT("settings.update.readiness.item.health"),
      );
      expect(item?.detail).toBe(
        activeT("settings.update.readiness.item.health_warning"),
      );
      expect(item?.detail).not.toBe(
        "settings.update.readiness.item.health_warning",
      );
      await setLanguage("en");
      expect(startReadiness(view, activeT).items.at(-1)?.detail).not.toBe(
        item?.detail,
      );
    } finally {
      await setLanguage("en");
    }
  });

  test("a failed update offers a retry with recovery guidance", () => {
    const view = makeView({
      status: FAILED_USB_DOWNLOAD,
      internet: USABLE_USB,
      transportChoice: "usb_internet",
    });
    expect(canStart(view, t)).toBe(true);
    expect(startLabel(view, t)).toBe("settings.update.retry");
    expect(failureSummary(FAILED_USB_DOWNLOAD, t)).toEqual({
      phaseLabel: "downloading",
      message: "GitHub release download timed out",
      detail: "Upstream connectivity dropped during fetch.",
      recoveryTitle: "settings.update.recovery.network.title",
      recoveryDetail: "settings.update.recovery.network.detail",
    });
    expect(startReadiness(view, t).title).toBe(
      "settings.update.recovery.title",
    );
  });

  test("retry stays enabled when the recovery checklist is blocked", () => {
    const view = makeView({
      status: FAILED_USB_DOWNLOAD,
      health: degradedHealth(),
      transportChoice: "usb_internet",
    });
    expect(canStart(view, t)).toBe(true);
    expect(activeTransport(view)).toBe("wifi");
    const readiness = startReadiness(view, t);
    expect(readiness.summary).toBe("settings.update.recovery.summary_blocked");
    expect(readiness.items).toContainEqual({
      label: "settings.update.recovery.item.next_step",
      detail: "settings.update.recovery.item.next_step_blocked",
      state: "blocked",
    });
  });
});

describe("update status", () => {
  test("keeps runtime asset verification visible for asset-related failures", () => {
    const status = createIdleUpdateStatus({
      state: "failed",
      phase: "installing",
      issues: [
        {
          phase: "installing",
          message: "static assets hash mismatch",
          detail: "Packaged artifacts are stale",
        },
      ],
    });
    status.runtime = { ...status.runtime, assets_verified: false };
    expect(currentStatusRows(status, t)).toContainEqual({
      label: "settings.update.runtime_assets_check",
      value: "settings.update.runtime_assets_bad",
    });
    const unrelated: UpdateStatusPayload = {
      ...status,
      issues: [{ phase: "downloading", message: "timeout", detail: "" }],
    };
    expect(
      currentStatusRows(unrelated, t).map((row) => row.label),
    ).not.toContain("settings.update.runtime_assets_check");
  });

  test("a failed Wi-Fi journey marks the failed stage and points at Wi-Fi recovery", () => {
    const status = createIdleUpdateStatus({
      state: "failed",
      phase: "restoring_hotspot",
      issues: [
        {
          phase: "restoring_hotspot",
          message: "Hotspot restart timed out",
          detail: "NetworkManager is still reconnecting to the uplink.",
        },
      ],
    });
    expect(failureSummary(status, t)?.recoveryTitle).toBe(
      "settings.update.recovery.wifi.title",
    );
    const stages = journeyStages(status, makeView({ status }), t);
    expect(stages.map((stage) => stage.phase)).toContain("stopping_hotspot");
    expect(
      stages.find((stage) => stage.phase === "restoring_hotspot")?.state,
    ).toBe("attention");
  });

  test("a running USB journey marks earlier stages done", () => {
    const status = createIdleUpdateStatus({
      state: "running",
      phase: "downloading",
      transport: "usb_internet",
    });
    const stages = journeyStages(status, makeView({ status }), t);
    expect(stages.map((stage) => stage.phase)).not.toContain(
      "stopping_hotspot",
    );
    expect(
      stages.find((stage) => stage.phase === "connecting_usb_internet")?.state,
    ).toBe("done");
    expect(stages.find((stage) => stage.phase === "downloading")?.state).toBe(
      "active",
    );
  });

  test("an empty log shows a state-specific placeholder", () => {
    expect(
      logPlaceholder(createIdleUpdateStatus({ state: "running" }), t),
    ).toEqual({
      title: "settings.update.log_running_title",
      body: "settings.update.log_running_body",
    });
    expect(
      logPlaceholder(createIdleUpdateStatus({ log_tail: ["line"] }), t),
    ).toBeNull();
  });

  test("health rows explain degradation and affected subsystems", () => {
    const health = degradedHealth();
    health.subsystems = {
      ...health.subsystems,
      database: {
        reason_codes: ["db_corruption_detected"],
        status: "unhealthy",
      },
      recorder: { reason_codes: [], status: "degraded" },
    };
    const rows = healthRows(health, t);
    expect(rows).toContainEqual({
      label: "settings.update.health.reasons",
      value:
        "settings.update.health.reason.persistence_write_error, settings.update.health.reason.processing_state.degraded",
    });
    expect(rows).toContainEqual({
      label: "settings.update.health.subsystems",
      value:
        "settings.update.health.subsystem.database: settings.update.health.subsystem_state.unhealthy (settings.update.health.reason.db_corruption_detected); settings.update.health.subsystem.recorder: settings.update.health.subsystem_state.degraded",
    });
    expect(rows).toContainEqual({
      label: "settings.update.health.persistence",
      value: "disk full",
    });
  });

  test("data loss reads as catalog text with locale-formatted counts", async () => {
    const healthy = createHealthyUpdateStatus();
    const health: HealthStatusPayload = {
      ...healthy,
      data_loss: {
        ...healthy.data_loss,
        affected_sensors: 2,
        tracked_sensors: 3,
        frames_dropped: 12345,
        queue_overflow_drops: 4,
        server_queue_drops: 0,
        parse_errors: 1,
      },
    };
    expect(healthRows(health, t)).toContainEqual({
      label: "settings.update.health.data_loss",
      value:
        'settings.update.health.data_loss_value:{"frames":"12,345","queue":"4","server":"0","parse":"1"}',
    });
    try {
      await setLanguage("nl");
      const rows = healthRows(health, activeT);
      expect(rows).toContainEqual({
        label: "Getroffen sensoren",
        value: "2 van 3",
      });
      const loss = rows.find((row) => row.label === "Gegevensverlies")?.value;
      expect(loss).toContain("12.345");
      expect(loss).not.toContain("frames=");
    } finally {
      await setLanguage("en");
    }
  });

  test.each(["en", "nl"] as const)(
    "every health code the server sends reads as %s text",
    async (language) => {
      // generated/health_codes.ts lists what evaluate_health can send; the
      // real catalogs must word each one, not echo the code or fall back.
      await setLanguage(language);
      try {
        const catalog = (
          language === "en"
            ? await import("../src/i18n/catalogs/en.json")
            : await import("../src/i18n/catalogs/nl.json")
        ).default as Record<string, string>;
        const texts = new Set(Object.values(catalog));
        const healthy = createHealthyUpdateStatus();
        const row = (health: HealthStatusPayload, label: string) =>
          healthRows(health, activeT).find(
            (entry) => entry.label === activeT(label),
          )?.value ?? "";
        const untranslated: string[] = [];
        const check = (code: string, text: string) => {
          if (!texts.has(text)) untranslated.push(`${code} -> ${text}`);
        };
        for (const reason of healthDegradationReasons) {
          const health = { ...healthy, degradation_reasons: [reason] };
          check(reason, row(health, "settings.update.health.reasons"));
        }
        const state = activeT(
          "settings.update.health.subsystem_state.degraded",
        );
        for (const name of healthSubsystemNames) {
          const health = {
            ...healthy,
            subsystems: { [name]: { status: "degraded", reason_codes: [] } },
          } satisfies HealthStatusPayload;
          const value = row(health, "settings.update.health.subsystems");
          check(name, value.slice(0, -`: ${state}`.length));
        }
        for (const code of healthSubsystemReasonCodes) {
          const health = {
            ...healthy,
            subsystems: {
              runtime: { status: "degraded", reason_codes: [code] },
            },
          } satisfies HealthStatusPayload;
          const value = row(health, "settings.update.health.subsystems");
          check(code, value.slice(value.indexOf(" (") + 2, -1));
        }
        for (const processing of healthProcessingStates) {
          const health = { ...healthy, processing_state: processing };
          check(
            processing,
            row(health, "settings.update.health.processing_state"),
          );
        }
        expect(untranslated).toEqual([]);
      } finally {
        await setLanguage("en");
      }
    },
  );

  test("a persistence write error marks the health badge bad, whatever the status", () => {
    const healthy = createHealthyUpdateStatus();
    const warn = { ...healthy, status: "warn" as const };
    expect(healthBadge(warn, t)).toEqual({
      text: "settings.update.health.state.warn",
      variant: "warn",
    });
    expect(
      healthBadge(
        {
          ...warn,
          persistence: { ...warn.persistence, write_error: "disk full" },
        },
        t,
      ),
    ).toEqual({ text: "settings.update.health.state.warn", variant: "bad" });
    expect(healthBadge(healthy, t).variant).toBe("ok");
  });

  test("formats durations compactly", () => {
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(42.9)).toBe("42s");
    expect(formatDuration(125)).toBe("2m 5s");
    expect(formatDuration(3725)).toBe("1h 2m 5s");
  });
});

describe("root-side helpers", () => {
  function outdatedView(version: string): UpdateView {
    const healthy = createHealthyUpdateStatus();
    return makeView({
      ssid: "Workshop",
      status: createIdleUpdateStatus({
        runtime: { ...createIdleUpdateStatus().runtime, version },
      }),
      health: {
        ...healthy,
        subsystems: {
          ...healthy.subsystems,
          root_side: {
            status: "degraded",
            reason_codes: ["root_side_outdated"],
          },
        },
        root_side: { ...healthy.root_side, state: "outdated" },
      },
    });
  }

  test("an outdated root side names the release tag to reinstall from", () => {
    const fix = rootSideFix(outdatedView("2026.10.4.32"), t);
    const tag = { tag: "server-v2026.10.4.32" };
    expect(fix).toEqual({
      summary: `settings.update.root_side.summary:${JSON.stringify(tag)}`,
      imageStep: `settings.update.root_side.image_step:${JSON.stringify(tag)}`,
      gitStep: `settings.update.root_side.git_step:${JSON.stringify(tag)}`,
      runbookLabel: "settings.update.root_side.runbook",
    });
    expect(rootSideFix(outdatedView("unknown"), t)?.gitStep).toContain(
      "settings.update.root_side.this_release",
    );
  });

  test("an outdated root side shows as its subsystem without blocking the update", () => {
    const view = outdatedView("2026.10.4.32");
    expect(canStart(view, t)).toBe(true);
    if (!view.health) {
      throw new Error("outdatedView always has health");
    }
    expect(healthRows(view.health, t)).toContainEqual({
      label: "settings.update.health.subsystems",
      value:
        "settings.update.health.subsystem.root_side: settings.update.health.subsystem_state.degraded (settings.update.health.reason.root_side_outdated)",
    });
  });

  test("a current or unmanaged root side shows no fix", () => {
    const healthy = createHealthyUpdateStatus();
    expect(rootSideFix(makeView(), t)).toBeNull();
    expect(
      rootSideFix(
        makeView({
          health: {
            ...healthy,
            root_side: { ...healthy.root_side, state: "not_installed" },
          },
        }),
        t,
      ),
    ).toBeNull();
  });
});

describe("USB internet status", () => {
  test("lists the uplink details that are present", () => {
    expect(internetBadge(USABLE_USB, t)).toEqual({
      text: "settings.internet.state.usable",
      variant: "ok",
    });
    expect(internetRows(USABLE_USB, t)).toEqual([
      {
        label: "settings.internet.detected",
        value: "settings.internet.bool.yes",
      },
      {
        label: "settings.internet.usable",
        value: "settings.internet.bool.yes",
      },
      { label: "settings.internet.interface", value: "usb0" },
      { label: "settings.internet.addresses", value: "192.168.42.17/24" },
      {
        label: "settings.internet.default_route",
        value: "settings.internet.bool.yes",
      },
      { label: "settings.internet.diagnostic", value: "USB internet ready" },
    ]);
    expect(
      internetBadge(createUsbInternetStatus({ detected: true }), t).variant,
    ).toBe("warn");
  });
});
