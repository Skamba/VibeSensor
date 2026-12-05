import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { createWsClient } from "../src/ws";
import { installWindowGlobal } from "./async_test_helpers";

class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  static instances: FakeWebSocket[] = [];

  readonly url: string;

  readyState = FakeWebSocket.CONNECTING;

  closeCalls = 0;

  onopen: WebSocket["onopen"] = null;

  onmessage: WebSocket["onmessage"] = null;

  onclose: WebSocket["onclose"] = null;

  onerror: WebSocket["onerror"] = null;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  static reset(): void {
    FakeWebSocket.instances = [];
  }

  send(): void {}

  close(): void {
    this.closeCalls += 1;
    this.readyState = FakeWebSocket.CLOSED;
    this.emitClose();
  }

  emitClose(): void {
    this.onclose?.call(
      this as unknown as WebSocket,
      new Event("close") as CloseEvent,
    );
  }

  emitOpen(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.call(this as unknown as WebSocket, new Event("open"));
  }

  emitMessage(payload: unknown): void {
    this.onmessage?.call(
      this as unknown as WebSocket,
      {
        data: JSON.stringify(payload),
      } as MessageEvent,
    );
  }
}

function installTimeoutHarness() {
  const originalSetTimeout = globalThis.setTimeout;
  const originalClearTimeout = globalThis.clearTimeout;
  let nextId = 1;
  const callbacks = new Map<
    number,
    { callback: () => void; delayMs: number }
  >();

  globalThis.setTimeout = ((handler: TimerHandler, delay?: number) => {
    const timeoutId = nextId;
    nextId += 1;
    callbacks.set(timeoutId, {
      callback: handler as () => void,
      delayMs: Number(delay ?? 0),
    });
    return timeoutId as unknown as ReturnType<typeof setTimeout>;
  }) as typeof setTimeout;

  globalThis.clearTimeout = ((timeoutId?: ReturnType<typeof setTimeout>) => {
    if (typeof timeoutId !== "number") {
      return;
    }
    callbacks.delete(timeoutId);
  }) as typeof clearTimeout;

  return {
    pendingTimeoutCount(): number {
      return callbacks.size;
    },
    pendingDelays(): number[] {
      return [...callbacks.values()].map((entry) => entry.delayMs);
    },
    fireNext(): void {
      const next = callbacks.entries().next();
      if (next.done) {
        throw new Error("No timeout callback installed");
      }
      const [timeoutId, entry] = next.value;
      callbacks.delete(timeoutId);
      entry.callback();
    },
    restore(): void {
      globalThis.setTimeout = originalSetTimeout;
      globalThis.clearTimeout = originalClearTimeout;
    },
  };
}

describe("createWsClient", () => {
  beforeEach(() => {
    installWindowGlobal();
    FakeWebSocket.reset();
    vi.stubGlobal("WebSocket", FakeWebSocket);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  test("exposes signal state and stores the latest payload reactively", () => {
    const client = createWsClient({
      url: "ws://example.test/ws",
    });

    client.connect();

    const socket = FakeWebSocket.instances[0];
    expect(socket?.url).toBe("ws://example.test/ws");

    socket?.emitOpen();
    expect(client.uiState.value).toBe("no_data");

    const payload = {
      spectra: {
        sensors: {
          "sensor-1": {},
        },
      },
    };
    socket?.emitMessage(payload);

    expect(client.uiState.value).toBe("connected");
    expect(client.latestPayload.value).toEqual(payload);

    client.close();
  });

  test("connect is idempotent while a socket is already opening or open", () => {
    const client = createWsClient({
      url: "ws://example.test/ws",
    });

    client.connect();
    client.connect();

    const socket = FakeWebSocket.instances[0];
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(socket?.closeCalls).toBe(0);

    socket?.emitOpen();
    client.connect();

    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(socket?.closeCalls).toBe(0);
    client.close();
  });

  test("ignores late messages and closes from stale sockets after reconnect", () => {
    const timeouts = installTimeoutHarness();
    try {
      const client = createWsClient({
        url: "ws://example.test/ws",
      });

      client.connect();
      const staleSocket = FakeWebSocket.instances[0];
      staleSocket?.emitOpen();
      staleSocket?.emitMessage({
        spectra: {
          sensors: {
            stale: {},
          },
        },
      });
      expect(client.uiState.value).toBe("connected");

      staleSocket?.close();
      expect(client.uiState.value).toBe("reconnecting");
      timeouts.fireNext();

      const currentSocket = FakeWebSocket.instances[1];
      expect(currentSocket?.url).toBe("ws://example.test/ws");
      currentSocket?.emitOpen();
      const currentPayload = {
        spectra: {
          sensors: {
            current: {},
          },
        },
      };
      currentSocket?.emitMessage(currentPayload);
      expect(client.uiState.value).toBe("connected");
      expect(client.latestPayload.value).toEqual(currentPayload);

      staleSocket?.emitMessage({
        spectra: {
          sensors: {
            late: {},
          },
        },
      });
      staleSocket?.emitClose();

      expect(client.uiState.value).toBe("connected");
      expect(client.latestPayload.value).toEqual(currentPayload);
      expect(timeouts.pendingTimeoutCount()).toBe(1);
      client.close();
    } finally {
      timeouts.restore();
    }
  });

  test("marks the transport stale after signal-backed message timing expires", () => {
    const originalDateNow = Date.now;
    const timeouts = installTimeoutHarness();
    let now = 1_000;
    Date.now = () => now;
    try {
      const client = createWsClient({
        url: "ws://example.test/ws",
        staleAfterMs: 10,
      });

      client.connect();

      const socket = FakeWebSocket.instances[0];
      socket?.emitOpen();
      socket?.emitMessage({
        spectra: {
          sensors: {
            "sensor-1": {},
          },
        },
      });

      expect(client.uiState.value).toBe("connected");
      expect(timeouts.pendingTimeoutCount()).toBe(1);
      expect(timeouts.pendingDelays()).toEqual([10]);

      now += 5;
      socket?.emitMessage({
        spectra: {
          sensors: {
            "sensor-1": {},
          },
        },
      });

      expect(client.uiState.value).toBe("connected");
      expect(timeouts.pendingTimeoutCount()).toBe(1);
      expect(timeouts.pendingDelays()).toEqual([10]);

      now += 25;
      timeouts.fireNext();

      expect(client.uiState.value).toBe("stale");
      client.close();
    } finally {
      Date.now = originalDateNow;
      timeouts.restore();
    }
  });

  test("dispose clears reconnect timers and leaves no active timeout lifecycle", () => {
    const timeouts = installTimeoutHarness();
    try {
      const client = createWsClient({
        url: "ws://example.test/ws",
      });

      client.connect();
      const socket = FakeWebSocket.instances[0];
      socket?.emitOpen();
      socket?.close();

      expect(client.uiState.value).toBe("reconnecting");
      expect(timeouts.pendingTimeoutCount()).toBe(1);

      client.dispose();
      expect(timeouts.pendingTimeoutCount()).toBe(0);
    } finally {
      timeouts.restore();
    }
  });
  test("reconnects a socket that went quiet instead of staying stale", () => {
    const originalDateNow = Date.now;
    const timeouts = installTimeoutHarness();
    let now = 1_000;
    Date.now = () => now;
    try {
      const client = createWsClient({
        url: "ws://example.test/ws",
        staleAfterMs: 10,
      });
      client.connect();
      const quiet = FakeWebSocket.instances[0];
      quiet?.emitOpen();
      quiet?.emitMessage({ spectra: { sensors: { "sensor-1": {} } } });

      now += 10;
      timeouts.fireNext();
      expect(client.uiState.value).toBe("stale");
      expect(timeouts.pendingTimeoutCount()).toBe(1);

      timeouts.fireNext();
      expect(quiet?.closeCalls).toBe(1);
      expect(FakeWebSocket.instances).toHaveLength(2);
      expect(client.uiState.value).toBe("reconnecting");
      client.close();
    } finally {
      Date.now = originalDateNow;
      timeouts.restore();
    }
  });

  test("a quiet socket that speaks again before its reconnect is kept", () => {
    const originalDateNow = Date.now;
    const timeouts = installTimeoutHarness();
    let now = 1_000;
    Date.now = () => now;
    const client = createWsClient({
      url: "ws://example.test/ws",
      staleAfterMs: 10,
    });
    try {
      client.connect();
      const socket = FakeWebSocket.instances[0];
      socket?.emitOpen();
      socket?.emitMessage({ spectra: { sensors: { "sensor-1": {} } } });
      now += 10;
      timeouts.fireNext();
      expect(client.uiState.value).toBe("stale");

      // A message arrives while the reconnect waits: only the stale watch stays.
      socket?.emitMessage({ spectra: { sensors: { "sensor-1": {} } } });
      expect(client.uiState.value).toBe("connected");
      expect(timeouts.pendingDelays()).toEqual([10]);
      expect(socket?.closeCalls).toBe(0);
      expect(FakeWebSocket.instances).toHaveLength(1);
    } finally {
      client.dispose();
      Date.now = originalDateNow;
      timeouts.restore();
    }
  });

  test("reconnects back off up to 15 s and start over once a socket delivers", () => {
    const timeouts = installTimeoutHarness();
    vi.spyOn(Math, "random").mockReturnValue(0);
    const client = createWsClient({ url: "ws://example.test/ws" });
    try {
      client.connect();
      const delays: number[] = [];
      for (let attempt = 0; attempt < 7; attempt += 1) {
        FakeWebSocket.instances.at(-1)?.emitClose();
        delays.push(...timeouts.pendingDelays());
        timeouts.fireNext();
      }
      expect(delays).toEqual([1200, 2400, 4800, 9600, 15000, 15000, 15000]);

      const socket = FakeWebSocket.instances.at(-1);
      socket?.emitOpen();
      socket?.emitMessage({ spectra: { sensors: { "sensor-1": {} } } });
      // The link worked: the next drop retries at the first delay again.
      socket?.emitClose();
      expect(timeouts.pendingDelays()).toEqual([1200]);
    } finally {
      client.dispose();
      vi.restoreAllMocks();
      timeouts.restore();
    }
  });

  test("an open socket that never sends anything is reconnected too", () => {
    const originalDateNow = Date.now;
    const timeouts = installTimeoutHarness();
    let now = 1_000;
    Date.now = () => now;
    try {
      const client = createWsClient({
        url: "ws://example.test/ws",
        staleAfterMs: 10,
      });
      client.connect();
      FakeWebSocket.instances[0]?.emitOpen();
      expect(timeouts.pendingDelays()).toEqual([10]);

      now += 10;
      timeouts.fireNext();
      expect(client.uiState.value).toBe("reconnecting");
      timeouts.fireNext();
      expect(FakeWebSocket.instances).toHaveLength(2);
      client.close();
    } finally {
      Date.now = originalDateNow;
      timeouts.restore();
    }
  });

  test("coming back to the page reconnects at once when the socket is gone or quiet", () => {
    const originalDateNow = Date.now;
    const timeouts = installTimeoutHarness();
    let visibility: DocumentVisibilityState = "hidden";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibility,
    });
    const showPage = () => {
      visibility = "visible";
      document.dispatchEvent(new Event("visibilitychange"));
    };
    let now = 1_000;
    Date.now = () => now;
    try {
      const client = createWsClient({ url: "ws://example.test/ws" });
      client.connect();
      const first = FakeWebSocket.instances[0];
      first?.emitOpen();
      first?.emitMessage({ spectra: { sensors: { "sensor-1": {} } } });

      // Back within a moment of the last message: the socket is kept.
      now += 500;
      showPage();
      expect(FakeWebSocket.instances).toHaveLength(1);

      // Back after the phone slept: no message for a while, so reconnect now.
      visibility = "hidden";
      now += 30_000;
      showPage();
      expect(first?.closeCalls).toBe(1);
      expect(FakeWebSocket.instances).toHaveLength(2);

      // Closed while hidden with a long backoff pending: reconnect now as well.
      const second = FakeWebSocket.instances[1];
      second?.close();
      expect(client.uiState.value).toBe("reconnecting");
      visibility = "hidden";
      showPage();
      expect(FakeWebSocket.instances).toHaveLength(3);

      client.dispose();
      visibility = "hidden";
      showPage();
      expect(FakeWebSocket.instances).toHaveLength(3);
    } finally {
      Date.now = originalDateNow;
      timeouts.restore();
      Reflect.deleteProperty(document, "visibilityState");
    }
  });
});
