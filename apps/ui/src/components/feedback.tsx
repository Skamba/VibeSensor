import { t } from "../i18n";

/** Inline save/validation feedback shared by the shell and settings pages. */
export interface Feedback {
  body: string;
  detail?: string;
  title?: string;
  tone?: "info" | "success" | "error";
  compact?: boolean;
}

function liveness(message: Feedback | null): "assertive" | "polite" {
  return message?.tone === "error" ? "assertive" : "polite";
}

export function FeedbackBlock(props: { message: Feedback; live?: boolean }) {
  const { message } = props;
  return (
    <div
      class="settings-feedback"
      data-tone={message.tone ?? "info"}
      data-compact={message.compact ? "true" : undefined}
      aria-live={props.live ? liveness(message) : undefined}
    >
      {message.title ? (
        <strong class="settings-feedback__title">{message.title}</strong>
      ) : null}
      <span class="settings-feedback__body">{message.body}</span>
      {message.detail ? (
        <span class="settings-feedback__detail">{message.detail}</span>
      ) : null}
    </div>
  );
}

export function FeedbackSlot(props: {
  id: string;
  message: Feedback | null;
  compact?: boolean;
}) {
  const { id, message } = props;
  return (
    <div
      id={id}
      class={
        props.compact
          ? "settings-feedback-slot settings-feedback-slot--compact"
          : "settings-feedback-slot"
      }
      hidden={message === null}
      aria-live={liveness(message)}
    >
      {message ? <FeedbackBlock message={message} /> : null}
    </div>
  );
}

/**
 * A settings tab whose saved values could not be loaded: the reason and a
 * retry, shown instead of a form that would otherwise save defaults.
 */
export function LoadFailedNotice(props: {
  id: string;
  message: string;
  onRetry: () => void;
}) {
  return (
    <div id={props.id} class="settings-layout">
      <FeedbackBlock
        live
        message={{
          tone: "error",
          title: t("settings.load_failed_title"),
          body: props.message,
          detail: t("settings.load_failed_detail"),
        }}
      />
      <div>
        <button type="button" class="btn" onClick={props.onRetry}>
          {t("settings.load_retry")}
        </button>
      </div>
    </div>
  );
}
