import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

type KeepAwake = typeof import("../src/keep_awake");

/** A fresh module per test: it keeps its video and wake lock at module level. */
async function load(): Promise<KeepAwake> {
  vi.resetModules();
  return await import("../src/keep_awake");
}

function video(): HTMLVideoElement | null {
  return document.querySelector<HTMLVideoElement>("#keepAwakeVideo");
}

function showPage(): void {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => "visible",
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

class FakeWakeLock extends EventTarget {
  released = false;
  async release(): Promise<void> {
    this.released = true;
    this.dispatchEvent(new Event("release"));
  }
}

describe("keep awake", () => {
  let play: ReturnType<typeof vi.fn<() => Promise<void>>>;
  let pause: ReturnType<typeof vi.fn<() => void>>;

  beforeEach(() => {
    document.body.innerHTML = "";
    play = vi.fn<() => Promise<void>>(() => Promise.resolve());
    pause = vi.fn<() => void>();
    vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(play);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(pause);
    Reflect.deleteProperty(navigator, "wakeLock");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    Reflect.deleteProperty(navigator, "wakeLock");
    Reflect.deleteProperty(document, "visibilityState");
  });

  test("over plain http, the Start tap plays a muted inline looping video until stop", async () => {
    const keepAwake = await load();
    keepAwake.startKeepAwake();

    const element = video();
    expect(element).not.toBeNull();
    expect(element?.muted).toBe(true);
    expect(element?.loop).toBe(true);
    expect(element?.hasAttribute("playsinline")).toBe(true);
    expect(
      [...(element?.querySelectorAll("source") ?? [])].map((s) => s.type),
    ).toEqual(["video/mp4", "video/webm"]);
    expect(element?.querySelector("source")?.getAttribute("src")).toMatch(
      /^data:video\/mp4;base64,/,
    );
    expect(play).toHaveBeenCalledTimes(1);
    expect(keepAwake.keepAwakeMode.value).toBe("video");

    // A second start (status poll after the tap) neither replays nor adds a video.
    keepAwake.startKeepAwake();
    expect(play).toHaveBeenCalledTimes(1);
    expect(document.querySelectorAll("video")).toHaveLength(1);

    keepAwake.stopKeepAwake();
    expect(pause).toHaveBeenCalled();
    expect(keepAwake.keepAwakeMode.value).toBe("off");

    // Coming back to the page after the run does not restart it.
    showPage();
    expect(play).toHaveBeenCalledTimes(1);
  });

  test("a refused play leaves the screen unguarded and says so", async () => {
    play.mockImplementation(() => Promise.reject(new Error("NotAllowed")));
    const keepAwake = await load();
    keepAwake.startKeepAwake();
    expect(keepAwake.keepAwakeMode.value).toBe("video");
    await vi.waitFor(() => expect(keepAwake.keepAwakeMode.value).toBe("off"));
    keepAwake.stopKeepAwake();
  });

  test("a wake lock replaces the video where the page may hold one", async () => {
    const lock = new FakeWakeLock();
    const request = vi.fn(() => Promise.resolve(lock));
    Object.defineProperty(navigator, "wakeLock", {
      configurable: true,
      value: { request },
    });
    const keepAwake = await load();
    keepAwake.startKeepAwake();
    await vi.waitFor(() =>
      expect(keepAwake.keepAwakeMode.value).toBe("wake-lock"),
    );
    expect(request).toHaveBeenCalledWith("screen");
    expect(pause).toHaveBeenCalled();

    keepAwake.stopKeepAwake();
    expect(lock.released).toBe(true);
    expect(keepAwake.keepAwakeMode.value).toBe("off");
  });

  test("starting twice before the lock arrives holds one lock, released on stop", async () => {
    // startRecording() calls start from the tap, and the keep-screen-on
    // effect calls it again in the same tick when the run turns pending.
    const locks: FakeWakeLock[] = [];
    const request = vi.fn(async () => {
      const lock = new FakeWakeLock();
      locks.push(lock);
      return lock;
    });
    Object.defineProperty(navigator, "wakeLock", {
      configurable: true,
      value: { request },
    });
    const keepAwake = await load();
    keepAwake.startKeepAwake();
    keepAwake.startKeepAwake();
    await vi.waitFor(() =>
      expect(keepAwake.keepAwakeMode.value).toBe("wake-lock"),
    );
    expect(request).toHaveBeenCalledTimes(1);

    keepAwake.stopKeepAwake();
    expect(locks.filter((lock) => !lock.released)).toEqual([]);
  });

  test("a refused wake lock can be asked for again", async () => {
    const lock = new FakeWakeLock();
    const request = vi
      .fn<() => Promise<FakeWakeLock>>()
      .mockRejectedValueOnce(new Error("NotAllowed"))
      .mockResolvedValueOnce(lock);
    Object.defineProperty(navigator, "wakeLock", {
      configurable: true,
      value: { request },
    });
    const keepAwake = await load();
    keepAwake.startKeepAwake();
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    await Promise.resolve();
    showPage();
    await vi.waitFor(() =>
      expect(keepAwake.keepAwakeMode.value).toBe("wake-lock"),
    );
    expect(request).toHaveBeenCalledTimes(2);
    keepAwake.stopKeepAwake();
  });

  test("a wake lock the browser drops mid-run is taken back on return", async () => {
    const locks: FakeWakeLock[] = [];
    const request = vi.fn(async () => {
      const lock = new FakeWakeLock();
      locks.push(lock);
      return lock;
    });
    Object.defineProperty(navigator, "wakeLock", {
      configurable: true,
      value: { request },
    });
    const keepAwake = await load();
    keepAwake.startKeepAwake();
    await vi.waitFor(() =>
      expect(keepAwake.keepAwakeMode.value).toBe("wake-lock"),
    );

    // Hiding the page: the browser releases the lock without being asked.
    locks[0]?.dispatchEvent(new Event("release"));
    expect(keepAwake.keepAwakeMode.value).toBe("off");

    showPage();
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(2));
    await vi.waitFor(() =>
      expect(keepAwake.keepAwakeMode.value).toBe("wake-lock"),
    );
    keepAwake.stopKeepAwake();
    expect(locks[1]?.released).toBe(true);
  });

  test("a lock that arrives after the run stopped is released at once", async () => {
    const lock = new FakeWakeLock();
    let grant: (value: FakeWakeLock) => void = () => {};
    const request = vi.fn(
      () =>
        new Promise<FakeWakeLock>((resolve) => {
          grant = resolve;
        }),
    );
    Object.defineProperty(navigator, "wakeLock", {
      configurable: true,
      value: { request },
    });
    const keepAwake = await load();
    keepAwake.startKeepAwake();
    keepAwake.stopKeepAwake();
    grant(lock);
    await vi.waitFor(() => expect(lock.released).toBe(true));
    expect(keepAwake.keepAwakeMode.value).toBe("off");
  });

  test("returning to the page mid-run takes the screen back", async () => {
    const keepAwake = await load();
    keepAwake.startKeepAwake();
    expect(play).toHaveBeenCalledTimes(1);
    showPage();
    expect(play).toHaveBeenCalledTimes(2);
    keepAwake.stopKeepAwake();
  });
});
