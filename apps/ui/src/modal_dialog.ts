import type { RefObject } from "preact";
import { useLayoutEffect } from "preact/hooks";

/** Connected and rendered (no `hidden` or `display: none` on the way up). */
function isShown(element: HTMLElement): boolean {
  return element.isConnected && element.getClientRects().length > 0;
}

/**
 * Shows the `<dialog>` in `dialog` as a native modal while `open`: the browser
 * makes the rest of the page inert, so Tab and screen readers stay inside it.
 * When it closes, focus goes back to whatever had it when it opened, or to
 * `fallback()` once that element is gone or hidden (a button on a view the
 * dialog navigated away from cannot take focus).
 */
export function useModalDialog(
  dialog: RefObject<HTMLDialogElement | null>,
  open: boolean,
  fallback: () => HTMLElement | null = () => null,
): void {
  useLayoutEffect(() => {
    const element = dialog.current;
    if (!open || !element) {
      return;
    }
    const active = document.activeElement;
    const opener =
      active instanceof HTMLElement && active !== document.body ? active : null;
    if (!element.open) {
      element.showModal();
    }
    return () => {
      // Close first: while it is modal the opener is inert and cannot focus.
      if (element.open) {
        element.close();
      }
      (opener && isShown(opener) ? opener : fallback())?.focus();
    };
  }, [open]);
}
