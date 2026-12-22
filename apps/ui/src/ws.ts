export type WsUiState =
  | "connecting"
  | "connected"
  | "reconnecting"
  | "stale"
  | "no_data";

/** An open socket this quiet has a dead link: the server pushes several times a
 * second. 3 s is too short on weaker Pi + hotspot links (false stale flicker). */
const STALE_AFTER_MS = 10_000;
/**
 * Coming back to the page after this long without a message reconnects at
 * once: a phone that slept or backgrounded the tab often keeps a socket that
 * looks open but is dead.
 */
const RESUME_QUIET_MS = 3000;
const RECONNECT_DELAY_MS = 1200;
const MAX_RECONNECT_DELAY_MS = 15_000;

function hasSpectra(payload: unknown): boolean {
  const { spectra } = (payload ?? {}) as { spectra?: { sensors?: object } };
  return Object.keys(spectra?.sensors ?? {}).length > 0;
}

/**
 * Opens the live socket and keeps it open for as long as the page lives. It
 * reconnects after a close or 10 s of silence (with backoff), and at once when
 * the page becomes visible again with the socket gone or quiet.
 */
export function openLiveSocket(
  url: string,
  on: { state(state: WsUiState): void; payload(payload: unknown): void },
): { send(message: object): void } {
  let ws: WebSocket | null = null;
  /** When the current socket opened or last delivered. */
  let lastHeardAtMs = 0;
  let hasData = false;
  let failedAttempts = 0;
  /** The one thing being waited for: silence, or the next reconnect. */
  let timer: ReturnType<typeof setTimeout> | undefined;

  function wait(delayMs: number, then: () => void): void {
    clearTimeout(timer);
    timer = setTimeout(then, delayMs);
  }

  function heard(): void {
    lastHeardAtMs = Date.now();
    wait(STALE_AFTER_MS, () => {
      on.state(hasData ? "stale" : "reconnecting");
      reconnectLater();
    });
  }

  function reconnectLater(): void {
    const delayMs = Math.min(
      MAX_RECONNECT_DELAY_MS,
      RECONNECT_DELAY_MS * 2 ** failedAttempts,
    );
    failedAttempts += 1;
    wait(Math.round(delayMs * (1 + 0.25 * Math.random())), reconnect);
  }

  function reconnect(): void {
    on.state("reconnecting");
    open();
  }

  function open(): void {
    clearTimeout(timer);
    const previous = ws;
    const socket = new WebSocket(url);
    // From here on events of the previous socket are ignored.
    ws = socket;
    previous?.close();
    hasData = false;

    socket.onopen = () => {
      if (ws === socket) {
        heard();
        on.state("no_data");
      }
    };
    socket.onmessage = (event) => {
      if (ws !== socket) {
        return;
      }
      let payload: unknown;
      try {
        payload = JSON.parse(event.data);
      } catch {
        return;
      }
      failedAttempts = 0;
      hasData ||= hasSpectra(payload);
      heard();
      on.state(hasData ? "connected" : "no_data");
      on.payload(payload);
    };
    socket.onclose = () => {
      if (ws === socket) {
        ws = null;
        on.state("reconnecting");
        reconnectLater();
      }
    };
  }

  document.addEventListener("visibilitychange", () => {
    const alive =
      ws?.readyState === WebSocket.CONNECTING ||
      (ws?.readyState === WebSocket.OPEN &&
        Date.now() - lastHeardAtMs < RESUME_QUIET_MS);
    if (document.visibilityState === "visible" && !alive) {
      failedAttempts = 0;
      reconnect();
    }
  });

  open();
  return {
    send(message) {
      if (ws?.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify(message));
      }
    },
  };
}
