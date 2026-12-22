import type { ComponentChildren, Ref } from "preact";

/** Help or advanced settings folded behind a "+" title on the settings pages. */
export function Disclosure(props: {
  id?: string;
  /** `inline` has no box of its own; `banner` stands out at the top of a page. */
  look?: "inline" | "banner";
  class?: string;
  title: string;
  caption?: string;
  captionId?: string;
  open?: boolean;
  onToggle?: (open: boolean) => void;
  detailsRef?: Ref<HTMLDetailsElement>;
  children: ComponentChildren;
}) {
  const { onToggle } = props;
  const classes = [
    "settings-help-disclosure",
    props.look && `settings-help-disclosure--${props.look}`,
    props.class,
  ];
  return (
    <details
      id={props.id}
      ref={props.detailsRef}
      class={classes.filter(Boolean).join(" ")}
      open={props.open}
      onToggle={onToggle && ((event) => onToggle(event.currentTarget.open))}
    >
      <summary class="settings-help-disclosure__summary">
        <span class="settings-help-disclosure__heading">
          <span class="settings-help-disclosure__title">{props.title}</span>
          {props.caption ? (
            <span
              id={props.captionId}
              class="settings-help-disclosure__caption"
            >
              {props.caption}
            </span>
          ) : null}
        </span>
      </summary>
      <div class="settings-help-disclosure__body">{props.children}</div>
    </details>
  );
}
