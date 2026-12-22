import type { Poll } from "./poll";

/** Starting and cancelling a job that runs on the Pi (an update, an ESP flash). */

/** *action*, ignoring calls made while one is still running (a double tap). */
export function oneAtATime(action: () => Promise<void>): () => Promise<void> {
  let running = false;
  return async () => {
    if (running) {
      return;
    }
    running = true;
    try {
      await action();
    } finally {
      running = false;
    }
  };
}

/** Cancels a job, then reads its status again. */
export function cancelJob(
  cancel: () => Promise<unknown>,
  status: Poll,
): () => Promise<void> {
  return oneAtATime(async () => {
    try {
      await cancel();
    } catch {
      // The job may already be finishing; the refresh shows how it ended.
    }
    await status.refresh();
  });
}
