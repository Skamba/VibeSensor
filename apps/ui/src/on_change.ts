import { effect, type ReadonlySignal, untracked } from "@preact/signals";

/** Calls *changed* whenever the signal takes another value, but not for the one it has now. */
export function onChange<T>(
  source: ReadonlySignal<T>,
  changed: (value: T) => void,
): void {
  let seen = source.peek();
  effect(() => {
    const value = source.value;
    if (value !== seen) {
      seen = value;
      untracked(() => changed(value));
    }
  });
}
