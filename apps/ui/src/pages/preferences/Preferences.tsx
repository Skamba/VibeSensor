import type { ComponentChildren } from "preact";

import { languagePreference, speedUnitPreference } from "../../app_store";
import { FeedbackSlot } from "../../components/feedback";
import { t } from "../../i18n";

function PreferenceField(props: {
  name: "speedUnit" | "language";
  class: string;
  label: string;
  preference: typeof languagePreference;
  children: ComponentChildren;
}) {
  const { selected, feedback, save } = props.preference;
  const selectId = `${props.name}Select`;
  const feedbackId = `${props.name}Feedback`;
  return (
    <div class="field">
      <label htmlFor={selectId}>{props.label}</label>
      <select
        id={selectId}
        class={props.class}
        aria-describedby={feedback.value ? feedbackId : undefined}
        aria-invalid={feedback.value ? "true" : undefined}
        value={selected.value}
        onChange={(event) => void save(event.currentTarget.value)}
      >
        {props.children}
      </select>
      <FeedbackSlot id={feedbackId} message={feedback.value} compact />
    </div>
  );
}

/** Settings → General: the speed unit and the language, saved on the Pi. */
export function Preferences() {
  return (
    <div class="panel card settings-layout">
      <div class="settings-groups">
        <section class="settings-group">
          <h3>{t("settings.general.display")}</h3>
          <div class="settings-subgrid settings-subgrid--aligned-labels">
            <PreferenceField
              name="speedUnit"
              class="unit-picker"
              label={t("speed.unit")}
              preference={speedUnitPreference}
            >
              <option value="kmh">{t("speed.unit.kmh")}</option>
              <option value="mps">{t("speed.unit.mps")}</option>
            </PreferenceField>
            <PreferenceField
              name="language"
              class="lang-picker"
              label={t("settings.language")}
              preference={languagePreference}
            >
              <option value="en">🇺🇸 English</option>
              <option value="nl">🇳🇱 Nederlands</option>
            </PreferenceField>
          </div>
          <div class="subtle settings-field-guidance">
            {t("settings.general.display_hint")}
          </div>
        </section>
      </div>
    </div>
  );
}
