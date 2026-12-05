import { afterEach, describe, expect, test, vi } from "vitest";
import {
  createRafAnimation,
  type RafApi,
} from "../src/pages/spectrum/spectrum_animation";

function createFakeRafApi() {
  let nextHandle = 1;
  const scheduled = new Map<number, FrameRequestCallback>();
  const cancelled: number[] = [];

  const api: RafApi = {
    cancelAnimationFrame(handle: number): void {
      cancelled.push(handle);
      scheduled.delete(handle);
    },
    requestAnimationFrame(callback: FrameRequestCallback): number {
      const handle = nextHandle;
      nextHandle += 1;
      scheduled.set(handle, callback);
      return handle;
    },
  };

  return { api, cancelled, scheduled };
}

describe("createRafAnimation", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  test("drives frames to completion and cancels pending work on stop", () => {
    const { api, cancelled, scheduled } = createFakeRafApi();
    const alphaFrames: number[] = [];
    let completed = 0;
    const animation = createRafAnimation(
      {
        durationMs: 10,
        onComplete: () => {
          completed += 1;
        },
        onFrame: (alpha) => {
          alphaFrames.push(alpha);
        },
      },
      api,
    );

    animation.start();
    animation.stop();
    expect(scheduled.size).toBe(0);
    expect(cancelled).toHaveLength(1);
    expect(completed).toBe(0);

    // The animation starts at 1000 ms; frames arrive at 1005 and 1020 ms.
    vi.spyOn(performance, "now").mockReturnValue(1_000);
    animation.start();

    const [firstFrame] = scheduled.values();
    scheduled.clear();
    firstFrame?.(1_005);

    const [secondFrame] = scheduled.values();
    scheduled.clear();
    secondFrame?.(1_020);

    expect(alphaFrames).toEqual([0.5, 1]);
    expect(completed).toBe(1);
    expect(scheduled.size).toBe(0);
  });
});
