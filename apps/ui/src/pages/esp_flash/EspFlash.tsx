import { useEffect, useRef } from "preact/hooks";

import { Disclosure } from "../../components/disclosure";
import {
  Card,
  emptyLogText,
  InlineEmpty,
  JobButtons,
  Note,
  Pill,
  ReadinessPanel,
  StageList,
  StatusGrid,
} from "../../components/maintenance";
import { t } from "../../i18n";
import {
  AUTO_PORT,
  canStart,
  historyItems,
  journeyNote,
  journeyStages,
  portLabel,
  readinessRows,
  readinessSummary,
  startLabel,
  startReadiness,
  statusBadge,
} from "./esp_flash_model";
import {
  cancelFlash,
  flashView,
  logText,
  refreshPorts,
  selectedPort,
  startFlash,
} from "./esp_flash_store";

function FlashLog() {
  const { status } = flashView.value;
  const text = logText.value;
  const empty = status.log_count === 0 && text === "";
  const panel = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const element = panel.current;
    if (!element || empty) {
      return;
    }
    const frame = requestAnimationFrame(() => {
      element.scrollTop = element.scrollHeight;
    });
    return () => cancelAnimationFrame(frame);
  }, [text, empty]);
  return (
    <div
      ref={panel}
      id="espFlashLogPanel"
      class={
        empty
          ? "maintenance-log-slot"
          : "maintenance-log-slot maintenance-log-panel"
      }
      aria-live="polite"
    >
      {empty ? (
        <InlineEmpty {...emptyLogText("esp_flash", status.state)} />
      ) : (
        <pre class="log-pre log-pre--contained">{text}</pre>
      )}
    </div>
  );
}

function FlashHistory() {
  const items = historyItems(flashView.value);
  if (items.length === 0) {
    return (
      <InlineEmpty
        title={t("settings.esp_flash.history_empty_title")}
        body={t("settings.esp_flash.history_empty_body")}
      />
    );
  }
  return (
    <ul class="maintenance-attempt-list">
      {items.map((item, index) => (
        <li class="maintenance-attempt" key={`${item.port}:${index}`}>
          <div class="maintenance-attempt__header">
            <Pill variant={item.badge.variant}>{item.badge.text}</Pill>
            <strong>{item.port}</strong>
          </div>
          <div class="maintenance-attempt__meta subtle">{item.meta}</div>
          {item.error ? <Note bad>{item.error}</Note> : null}
        </li>
      ))}
    </ul>
  );
}

export function EspFlash() {
  const view = flashView.value;
  const running = view.status.state === "running";
  const badge = statusBadge(view);
  const rows = readinessRows(view);
  const note = journeyNote(view);
  return (
    <div class="panel card">
      <div class="maintenance-layout maintenance-layout--compact">
        <div class="maintenance-stack">
          <Card
            hero
            title={t("settings.esp_flash.title")}
            subtitle={t("settings.esp_flash.hint")}
            badge={
              <Pill id="espFlashStatusBanner" variant={badge.variant}>
                {badge.text}
              </Pill>
            }
          >
            <div class="maintenance-card__body maintenance-card__body--hero">
              <div class="manual-speed-row">
                <label htmlFor="espFlashPortSelect">
                  {t("settings.esp_flash.port")}
                </label>
                <select
                  id="espFlashPortSelect"
                  disabled={running}
                  value={selectedPort.value}
                  onChange={(event) => {
                    selectedPort.value = event.currentTarget.value || AUTO_PORT;
                  }}
                >
                  <option value={AUTO_PORT}>
                    {t("settings.esp_flash.auto_detect")}
                  </option>
                  {view.ports.map((port) => (
                    <option key={port.port} value={port.port}>
                      {portLabel(port)}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  id="espFlashRefreshPortsBtn"
                  class="btn btn--muted"
                  disabled={running}
                  onClick={() => void refreshPorts()}
                >
                  {t("settings.esp_flash.refresh_ports")}
                </button>
              </div>
              <div
                id="espFlashStartSummary"
                class="maintenance-stack maintenance-stack--tight"
                aria-live="polite"
              >
                <ReadinessPanel model={startReadiness(view)} />
              </div>
              <div
                id="espFlashReadinessPanel"
                class="maintenance-stack maintenance-stack--tight"
                aria-live="polite"
              >
                <div class="maintenance-stack maintenance-stack--tight">
                  <div class="subtle">{readinessSummary(view)}</div>
                  {rows.length > 0 ? <StatusGrid rows={rows} /> : null}
                  {view.status.error ? (
                    <Note bad>{view.status.error}</Note>
                  ) : null}
                </div>
              </div>
              <Disclosure
                look="inline"
                title={t("maintenance.details_title")}
                caption={t("settings.esp_flash.details_caption")}
              >
                <Note>{t("settings.esp_flash.preflight_note")}</Note>
              </Disclosure>
              <JobButtons
                startId="espFlashStartBtn"
                cancelId="espFlashCancelBtn"
                running={running}
                canStart={canStart(view)}
                startLabel={startLabel(view)}
                cancelLabel={t("settings.esp_flash.cancel")}
                onStart={startFlash}
                onCancel={cancelFlash}
              />
            </div>
          </Card>

          <div class="maintenance-pair-grid maintenance-pair-grid--focus">
            <Card title={t("settings.esp_flash.journey_title")}>
              <div
                id="espFlashJourneyPanel"
                class="maintenance-stack maintenance-stack--tight"
                aria-live="polite"
              >
                <div class="maintenance-journey">
                  {note ? <Note bad>{note}</Note> : null}
                  <StageList stages={journeyStages(view)} />
                </div>
              </div>
            </Card>
            <Card
              title={t("settings.esp_flash.logs_title")}
              subtitle={t("settings.esp_flash.logs_intro")}
            >
              <FlashLog />
            </Card>
          </div>

          <Card
            title={t("settings.esp_flash.history")}
            subtitle={t("settings.esp_flash.history_intro")}
          >
            <div
              id="espFlashHistoryPanel"
              class="maintenance-stack maintenance-stack--tight"
            >
              <FlashHistory />
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
