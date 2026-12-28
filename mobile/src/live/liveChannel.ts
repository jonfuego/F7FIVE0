/** App client for the live channel (Server-Sent Events, server to client only).
 *
 * React Native has no built-in EventSource and its fetch does not stream
 * reliably, so the default transport uses XMLHttpRequest (which RN implements)
 * and parses the SSE byte stream incrementally from xhr.responseText. The whole
 * module is dependency-injected (transport, timers) so it
 * unit-tests in Node with no native modules, like the api client.
 *
 * Auth: the app holds a Bearer token (ApiClient keeps it in memory). A getter
 * supplies it so the channel always uses the current token, and a 401 ends the
 * stream and triggers a reconnect that fetches a fresh token.
 *
 * Features: parses the typed envelope, is heartbeat-aware (a missed heartbeat
 * forces a reconnect), and reconnects with exponential backoff. The transport
 * rationale (SSE over WebSockets) is in docs/realtime.md.
 *
 * Watch Together (spec section 9, amendment A1), all opt-in through deps so a
 * channel without them behaves as before:
 *   - `clientId` is sent as `/api/live?client_id=` on every (re)connect;
 *   - `refresh` is the ApiClient token refresh. It runs before the reconnect that
 *     follows a 401 (once per attempt, and that attempt still backs off, so a
 *     refresh that does not help can not loop) and after `hub.bye token_expired`;
 *   - `hub.bye {reason}`: `token_expired` refreshes then reconnects at once (no
 *     backoff); `session_ended`, `user_inactive` and `replaced` stop (no
 *     reconnect; the signed-out flow or the user takes over); `overflow` and any
 *     unknown reason reconnect with backoff and no refresh, like a network error.
 */

// The typed event envelope. Mirrors services/live_hub.LiveEvent on the server.
export type LiveEvent<T = unknown> = {
  type: string;
  data: T;
  /** Server UNIX time (seconds) the event was created. */
  ts: number;
  /** Unique event id (usable for dedupe). */
  id: string;
};

export type LiveStatus = "connecting" | "open" | "reconnecting" | "closed";

export type ByeReason = "token_expired" | "session_ended" | "user_inactive" | "replaced" | "overflow";

/** What the channel does after `hub.bye {reason}`. Same table as the web's
 * frontend/lib/live.ts. An unknown reason is treated like a dropped network. */
export type ByeAction = "refresh_reconnect_now" | "reconnect_backoff" | "stop";

export function byeAction(reason: unknown): ByeAction {
  switch (reason) {
    case "token_expired":
      return "refresh_reconnect_now";
    case "session_ended":
    case "user_inactive":
    case "replaced":
      return "stop";
    default:
      return "reconnect_backoff";
  }
}

/** A single SSE connection. Resolves (or rejects) only when the stream ends;
 * calls onFrame for every raw SSE `data:` payload while open. The default
 * implementation is xhrTransport below; tests inject a fake. */
export interface LiveTransport {
  open(args: {
    url: string;
    token: string | null;
    onOpen: () => void;
    onFrame: (data: string) => void;
    onClose: (info: { status: number }) => void;
  }): { close: () => void };
}

export type LiveChannelDeps = {
  /** Fixed base URL, or a getter so the server can change at runtime. */
  baseUrl: string | (() => string);
  /** Returns the current access token (or null when signed out). */
  getToken: () => string | null;
  onEvent?: (event: LiveEvent) => void;
  onStatus?: (status: LiveStatus) => void;
  transport?: LiveTransport;
  baseBackoffMs?: number;
  maxBackoffMs?: number;
  /** No frame within this window => assume dead and reconnect. Server pings
   * ~every 20s, so 45s is safe. */
  heartbeatTimeoutMs?: number;
  setTimeoutImpl?: typeof setTimeout;
  clearTimeoutImpl?: typeof clearTimeout;
  /** Watch Together: this app run's client id, sent on every (re)connect. */
  clientId?: string;
  /** Watch Together: the ApiClient token refresh (see the header). */
  refresh?: () => Promise<unknown>;
  /** Called once per `hub.bye`, after the channel decided what to do. */
  onBye?: (reason: string, action: ByeAction) => void;
};

const DEFAULTS = {
  baseBackoffMs: 1000,
  maxBackoffMs: 30000,
  heartbeatTimeoutMs: 45000,
};

export class LiveChannel {
  private conn: { close: () => void } | null = null;
  private status: LiveStatus = "closed";
  private attempt = 0;
  private stopped = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setTimeout> | null = null;
  /** Bumped whenever the current stream is left, so a late close or frame from
   * an old stream (the server closes right after a bye) does nothing. */
  private generation = 0;

  private readonly baseUrlSource: string | (() => string);
  private readonly getToken: () => string | null;
  private readonly onEvent?: (event: LiveEvent) => void;
  private readonly onStatus?: (status: LiveStatus) => void;
  private readonly transport: LiveTransport;
  private readonly baseBackoffMs: number;
  private readonly maxBackoffMs: number;
  private readonly heartbeatTimeoutMs: number;
  private readonly setTimeoutImpl: typeof setTimeout;
  private readonly clearTimeoutImpl: typeof clearTimeout;
  private readonly clientId?: string;
  private readonly refresh?: () => Promise<unknown>;
  private readonly onBye?: (reason: string, action: ByeAction) => void;

  constructor(deps: LiveChannelDeps) {
    this.baseUrlSource = deps.baseUrl;
    this.getToken = deps.getToken;
    this.onEvent = deps.onEvent;
    this.onStatus = deps.onStatus;
    this.transport = deps.transport ?? xhrTransport;
    this.baseBackoffMs = deps.baseBackoffMs ?? DEFAULTS.baseBackoffMs;
    this.maxBackoffMs = deps.maxBackoffMs ?? DEFAULTS.maxBackoffMs;
    this.heartbeatTimeoutMs = deps.heartbeatTimeoutMs ?? DEFAULTS.heartbeatTimeoutMs;
    this.setTimeoutImpl = deps.setTimeoutImpl ?? setTimeout;
    this.clearTimeoutImpl = deps.clearTimeoutImpl ?? clearTimeout;
    this.clientId = deps.clientId;
    this.refresh = deps.refresh;
    this.onBye = deps.onBye;
  }

  private get baseUrl(): string {
    const v = typeof this.baseUrlSource === "function" ? this.baseUrlSource() : this.baseUrlSource;
    return v.replace(/\/+$/, "");
  }

  connect(): void {
    this.stopped = false;
    this.open();
  }

  close(): void {
    this.stopped = true;
    this.generation += 1;
    this.clearTimers();
    if (this.conn) {
      this.conn.close();
      this.conn = null;
    }
    this.setStatus("closed");
  }

  getStatus(): LiveStatus {
    return this.status;
  }

  private open(): void {
    this.clearTimers();
    this.setStatus(this.attempt === 0 ? "connecting" : "reconnecting");
    const gen = ++this.generation;
    const query = this.clientId ? `?client_id=${encodeURIComponent(this.clientId)}` : "";
    const conn = this.transport.open({
      url: `${this.baseUrl}/api/live${query}`,
      token: this.getToken(),
      onOpen: () => {
        if (gen !== this.generation) return;
        this.attempt = 0;
        this.setStatus("open");
        this.armHeartbeat();
      },
      onFrame: (data: string) => {
        if (gen !== this.generation) return;
        this.armHeartbeat();
        let parsed: LiveEvent | null = null;
        try {
          parsed = JSON.parse(data) as LiveEvent;
        } catch {
          return;
        }
        if (!parsed) return;
        this.onEvent?.(parsed);
        if (parsed.type === "hub.bye") this.handleBye(parsed.data);
      },
      onClose: ({ status }) => {
        if (gen !== this.generation) return;
        // A 401: the access token expired under the stream. Refresh once, then
        // reconnect (still with backoff, so a refresh that does not help can not loop).
        this.scheduleReconnect({ refreshFirst: status === 401 });
      },
    });
    this.conn = conn;
  }

  private handleBye(data: unknown): void {
    const reason = String((data as { reason?: unknown } | null)?.reason ?? "");
    const action = byeAction(reason);
    if (action === "stop") {
      this.close();
    } else if (action === "refresh_reconnect_now") {
      this.attempt = 0;
      this.scheduleReconnect({ refreshFirst: true, immediate: true });
    } else {
      this.scheduleReconnect();
    }
    this.onBye?.(reason, action);
  }

  private scheduleReconnect(opts: { refreshFirst?: boolean; immediate?: boolean } = {}): void {
    if (this.stopped) return;
    this.clearTimers();
    this.generation += 1;
    if (this.conn) {
      this.conn.close();
      this.conn = null;
    }
    const delay = opts.immediate ? 0 : Math.min(this.maxBackoffMs, this.baseBackoffMs * 2 ** this.attempt);
    this.attempt += 1;
    this.setStatus("reconnecting");
    const refreshFirst = !!opts.refreshFirst && !!this.refresh;
    this.reconnectTimer = this.setTimeoutImpl(() => {
      this.reconnectTimer = null;
      if (refreshFirst) void this.refreshThenOpen();
      else this.open();
    }, delay);
  }

  private async refreshThenOpen(): Promise<void> {
    const gen = this.generation;
    try {
      await this.refresh?.();
    } catch {
      // The refresh failed (network, or the session is gone and the signed-out
      // flow takes over). Try again later without another refresh.
      if (gen === this.generation) this.scheduleReconnect();
      return;
    }
    if (this.stopped || gen !== this.generation) return;
    this.open();
  }

  private armHeartbeat(): void {
    if (this.heartbeatTimer) this.clearTimeoutImpl(this.heartbeatTimer);
    this.heartbeatTimer = this.setTimeoutImpl(() => {
      this.scheduleReconnect();
    }, this.heartbeatTimeoutMs);
  }

  private clearTimers(): void {
    if (this.reconnectTimer) {
      this.clearTimeoutImpl(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.heartbeatTimer) {
      this.clearTimeoutImpl(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private setStatus(s: LiveStatus): void {
    if (this.status === s) return;
    this.status = s;
    this.onStatus?.(s);
  }
}

/** Parse complete SSE frames out of a growing buffer. Returns the `data:`
 * payloads found and the leftover (incomplete) tail. Exported for tests. */
export function parseSseChunk(buffer: string): { payloads: string[]; rest: string } {
  const payloads: string[] = [];
  // Frames are separated by a blank line.
  let idx: number;
  let rest = buffer;
  // Normalize CRLF so the split works regardless of line endings.
  rest = rest.replace(/\r\n/g, "\n");
  while ((idx = rest.indexOf("\n\n")) !== -1) {
    const frame = rest.slice(0, idx);
    rest = rest.slice(idx + 2);
    const dataLines = frame
      .split("\n")
      .filter((l) => l.startsWith("data:"))
      .map((l) => l.slice("data:".length).trimStart());
    if (dataLines.length > 0) payloads.push(dataLines.join("\n"));
  }
  return { payloads, rest };
}

/** Default transport: XMLHttpRequest with incremental responseText parsing.
 * RN implements XMLHttpRequest and fires onprogress as bytes arrive. */
export const xhrTransport: LiveTransport = {
  open({ url, token, onOpen, onFrame, onClose }) {
    const xhr = new XMLHttpRequest();
    let consumed = 0;
    let buffer = "";
    let opened = false;

    xhr.open("GET", url, true);
    xhr.setRequestHeader("Accept", "text/event-stream");
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);

    xhr.onreadystatechange = () => {
      if (xhr.readyState === xhr.HEADERS_RECEIVED && !opened) {
        opened = true;
        if (xhr.status >= 200 && xhr.status < 300) onOpen();
      }
    };
    xhr.onprogress = () => {
      const text = xhr.responseText;
      const fresh = text.slice(consumed);
      consumed = text.length;
      buffer += fresh;
      const { payloads, rest } = parseSseChunk(buffer);
      buffer = rest;
      for (const p of payloads) onFrame(p);
    };
    xhr.onerror = () => onClose({ status: xhr.status || 0 });
    xhr.onload = () => onClose({ status: xhr.status || 0 });

    try {
      xhr.send();
    } catch {
      onClose({ status: 0 });
    }

    return {
      close: () => {
        try {
          xhr.abort();
        } catch {
          // ignore
        }
      },
    };
  },
};

/** Fetch the server clock and estimate the offset + round-trip to it.
 *
 * offsetMs is (serverClock - localClock) at the request midpoint; add it to a
 * local Date.now() to estimate the server clock. Used so live positions and
 * watch-together sync reference one authoritative clock. */
export async function fetchServerClock(
  baseUrl: string,
  fetchImpl: typeof fetch = fetch,
): Promise<{ offsetMs: number; rttMs: number }> {
  const t0 = Date.now();
  const res = await fetchImpl(`${baseUrl.replace(/\/+$/, "")}/api/time`);
  const t1 = Date.now();
  const body = (await res.json()) as { unix_ms: number };
  const rttMs = t1 - t0;
  const localMid = t0 + rttMs / 2;
  return { offsetMs: body.unix_ms - localMid, rttMs };
}
