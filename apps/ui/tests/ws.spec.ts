import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { openLiveSocket, type WsUiState } from "../src/ws";
import { FakeWebSocket } from "./fake_web_socket";

const DATA = { spectra: { sensors: { "sensor-1": {} } } };

let state: WsUiState;
let payloads: unknown[];
let visibility: DocumentVisibilityState;

const sockets = () => FakeWebSocket.all;
const closed = (socket: FakeWebSocket) =>
  socket.readyState === FakeWebSocket.CLOSED;
function showPage(): void {
  visibility = "visible";
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(0);
  vi.stubGlobal("WebSocket", FakeWebSocket);
  // Each client listens for the life of its page: end the last one's here.
  vi.stubGlobal("document", new EventTarget());
  Object.defineProperty(document, "visibilityState", {
    get: () => visibility,
  });
  FakeWebSocket.all = [];
  payloads = [];
  state = "connecting";
  visibility = "visible";
  openLiveSocket("ws://example.test/ws", {
    state: (next) => {
      state = next;
    },
    payload: (payload) => payloads.push(payload),
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("is connected once a payload carries spectra", () => {
  const [socket] = sockets();
  expect(socket.url).toBe("ws://example.test/ws");
  expect(state).toBe("connecting");
  socket.open();
  expect(state).toBe("no_data");
  socket.push({ sensors: [] });
  expect(state).toBe("no_data");
  socket.push(DATA);
  expect(state).toBe("connected");
  // Most pushes carry no spectra: the link stays connected.
  socket.push({ sensors: [] });
  expect(state).toBe("connected");
  expect(payloads).toEqual([{ sensors: [] }, DATA, { sensors: [] }]);
});

test("ignores what a replaced socket still does", () => {
  const [old] = sockets();
  old.open();
  old.push(DATA);
  old.close();
  expect(state).toBe("reconnecting");
  vi.advanceTimersByTime(1200);
  const [, current] = sockets();
  current.open();
  current.push(DATA);

  old.push({ late: true });
  old.close();
  expect(state).toBe("connected");
  expect(payloads).toEqual([DATA, DATA]);
  expect(vi.getTimerCount()).toBe(1);
});

test("a socket quiet for 10 s goes stale and is replaced", () => {
  const [socket] = sockets();
  socket.open();
  socket.push(DATA);
  vi.advanceTimersByTime(9_000);
  socket.push(DATA);
  vi.advanceTimersByTime(9_999);
  expect(state).toBe("connected");
  vi.advanceTimersByTime(1);
  expect(state).toBe("stale");

  vi.advanceTimersByTime(1200);
  expect(closed(socket)).toBe(true);
  expect(sockets()).toHaveLength(2);
  expect(state).toBe("reconnecting");
});

test("a quiet socket that speaks again before its reconnect is kept", () => {
  const [socket] = sockets();
  socket.open();
  socket.push(DATA);
  vi.advanceTimersByTime(10_000);
  expect(state).toBe("stale");
  socket.push(DATA);
  expect(state).toBe("connected");
  vi.advanceTimersByTime(9_999);
  expect(closed(socket)).toBe(false);
  expect(sockets()).toHaveLength(1);
});

test("an open socket that never sends anything is replaced too", () => {
  sockets()[0].open();
  vi.advanceTimersByTime(10_000);
  expect(state).toBe("reconnecting");
  vi.advanceTimersByTime(1200);
  expect(sockets()).toHaveLength(2);
});

test("reconnects back off up to 15 s and start over once a socket delivers", () => {
  for (const delayMs of [1200, 2400, 4800, 9600, 15_000, 15_000]) {
    const opened = sockets().length;
    FakeWebSocket.last().close();
    vi.advanceTimersByTime(delayMs - 1);
    expect(sockets()).toHaveLength(opened);
    vi.advanceTimersByTime(1);
    expect(sockets()).toHaveLength(opened + 1);
  }
  const opened = sockets().length;
  FakeWebSocket.last().open();
  FakeWebSocket.last().push(DATA);
  // The link worked: the next drop retries at the first delay again.
  FakeWebSocket.last().close();
  vi.advanceTimersByTime(1200);
  expect(sockets()).toHaveLength(opened + 1);
});

test("coming back to the page reconnects at once when the socket is gone or quiet", () => {
  const [first] = sockets();
  // Still connecting: nothing to replace yet.
  showPage();
  first.open();
  first.push(DATA);

  // Back within a moment of the last message: the socket is kept.
  vi.advanceTimersByTime(500);
  showPage();
  expect(sockets()).toHaveLength(1);

  // Back after the phone slept: no message for a while, so reconnect now.
  vi.advanceTimersByTime(5_000);
  showPage();
  expect(closed(first)).toBe(true);
  expect(sockets()).toHaveLength(2);

  // Closed while hidden with a backoff pending: only coming back reconnects.
  sockets()[1].close();
  expect(state).toBe("reconnecting");
  visibility = "hidden";
  document.dispatchEvent(new Event("visibilitychange"));
  expect(sockets()).toHaveLength(2);
  showPage();
  expect(sockets()).toHaveLength(3);
  expect(vi.getTimerCount()).toBe(0);
});
