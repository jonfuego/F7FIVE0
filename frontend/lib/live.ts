// Web client for the live channel (Server-Sent Events, server to client only).
//
// Connects to the BFF route /api/live (which swaps the session cookie for the
// Bearer token and streams the backend's text/event-stream back). Parses the
// typed event envelope, is heartbeat-aware (a missed heartbeat forces a
// reconnect), and reconnects with exponential backoff. There is no client-to-server
// publish route; a feature that needs one gets its own typed route.
//
// Watch Together additions (spec sections 3.1 and 9):
//   - the channel opens `/api/live?client_id=<uuid>`; the id is random per page
//     load, kept in memory, and sent again on every reconnect;
//   - before EVERY reconnect it runs `refresh()` (default: GET /api/session/me
//     through client-api.ts, which refreshes an expired access cookie), so a
//     reconnect after the 15 minute token expiry does not loop on 401;
//   - `hub.bye {reason}` decides what happens next: `token_expired` refreshes and
//     reconnects at once, `overflow` reconnects with backoff, and `session_ended`,
//     `user_inactive` and `replaced` do not reconnect;
//   - one channel per tab (`liveManager`), opened only while someone listens and
//     the caller says rooms are on and the user is signed in.
//
// The server names every frame (`event: <type>`), and an EventSource delivers a
// named event only to a listener for that name (`onmessage` sees unnamed events
// only), so the channel registers a listener per known type.
//
// Transport rationale (WebSocket vs SSE) is in docs/realtime.md: the
// EventSource goes through the cookie-to-Bearer BFF route, which cannot
// accept a WebSocket Upgrade, and rides the same long-HTTP path HLS uses.

"use client";

import { apiGet } from "./client-api.ts";

// The typed event envelope. Mirrors services/live_hub.LiveEvent on the server.
export type LiveEvent<T = unknown> = {
  type: string;
  data: T;
  // Server UNIX time (seconds) the event was created.
  ts: number;
  // Unique event id (usable for dedupe).
  id: string;
};

export type LiveStatus = "connecting" | "open" | "reconnecting" | "closed";

export type ByeReason =
  | "token_expired"
  | "session_ended"
  | "user_inactive"
  | "replaced"
  | "overflow";

/** What the channel does after `hub.bye {reason}`. An unknown reason is treated
 * like a dropped network: reconnect with backoff. */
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

// Every event type the server sends on this stream. An EventSource only sees a
// named event through a listener of that name.
export const LIVE_EVENT_TYPES = [
  "hub.hello",
  "hub.ping",
  "hub.bye",
  "library.scan_finished",
  "room.invite",
  "room.state",
  "room.members",
  "room.member_sync",
  "room.message",
  "room.message_deleted",
  "room.reaction",
  "room.removed",
  "room.ended",
] as const;

export type LiveChannelOptions = {
  // Called for every event received (including hub.hello / hub.ping / hub.bye).
  onEvent?: (event: LiveEvent) => void;
  // Called when the connection status changes.
  onStatus?: (status: LiveStatus) => void;
  // Called once for each `hub.bye`, after the channel has decided what to do.
  onBye?: (reason: string, action: ByeAction) => void;
  // Base reconnect delay in ms (doubles each attempt up to maxBackoffMs).
  baseBackoffMs?: number;
  maxBackoffMs?: number;
  // If no frame (event or heartbeat) arrives within this window, assume the
  // link is dead and reconnect. The server pings every ~20s, so 45s is safe.
  heartbeatTimeoutMs?: number;
  // This tab's client id (a UUID). Generated when absent.
  clientId?: string;
  // Runs before every reconnect. Default: GET /api/session/me, which refreshes
  // an expired access cookie. A rejection counts as a failed attempt (backoff).
  refresh?: () => Promise<unknown>;
  // Injectable for tests. Defaults to the global EventSource.
  eventSourceFactory?: (url: string) => EventSourceLike;
};

// The slice of EventSource the channel uses, so tests can supply a fake.
export interface EventSourceLike {
  onopen: ((this: unknown, ev: Event) => void) | null;
  onmessage: ((this: unknown, ev: MessageEvent) => void) | null;
  onerror: ((this: unknown, ev: Event) => void) | null;
  addEventListener(type: string, listener: (ev: MessageEvent) => void): void;
  close: () => void;
}

const DEFAULTS = {
  baseBackoffMs: 1000,
  maxBackoffMs: 30000,
  heartbeatTimeoutMs: 45000,
};

/** A random UUID for this page load. */
export function newClientId(): string {
  const c = (globalThis as { crypto?: Crypto }).crypto;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  const b = new Uint8Array(16);
  if (c) c.getRandomValues(b);
  else for (let i = 0; i < 16; i++) b[i] = Math.floor(Math.random() * 256);
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

async function refreshViaSessionMe(): Promise<void> {
  await apiGet("/api/session/me");
}

export class LiveChannel {
  private es: EventSourceLike | null = null;
  private status: LiveStatus = "closed";
  private attempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setTimeout> | null = null;
  private stopped = false;
  private generation = 0;
  readonly clientId: string;
  private readonly opts: Required<
    Omit<
      LiveChannelOptions,
      "onEvent" | "onStatus" | "onBye" | "eventSourceFactory" | "clientId" | "refresh"
    >
  > &
    Pick<LiveChannelOptions, "onEvent" | "onStatus" | "onBye">;
  private readonly refresh: () => Promise<unknown>;
  private readonly makeES: (url: string) => EventSourceLike;

  constructor(options: LiveChannelOptions = {}) {
    this.opts = {
      baseBackoffMs: options.baseBackoffMs ?? DEFAULTS.baseBackoffMs,
      maxBackoffMs: options.maxBackoffMs ?? DEFAULTS.maxBackoffMs,
      heartbeatTimeoutMs: options.heartbeatTimeoutMs ?? DEFAULTS.heartbeatTimeoutMs,
      onEvent: options.onEvent,
      onStatus: options.onStatus,
      onBye: options.onBye,
    };
    this.clientId = options.clientId ?? newClientId();
    this.refresh = options.refresh ?? refreshViaSessionMe;
    this.makeES =
      options.eventSourceFactory ??
      ((url: string) => new EventSource(url) as unknown as EventSourceLike);
  }

  /** Open the channel. Safe to call once; use close() to tear down. */
  connect(): void {
    this.stopped = false;
    this.open();
  }

  /** Permanently close the channel and cancel any pending reconnect. */
  close(): void {
    this.stopped = true;
    this.generation += 1;
    this.clearTimers();
    if (this.es) {
      this.es.close();
      this.es = null;
    }
    this.setStatus("closed");
  }

  getStatus(): LiveStatus {
    return this.status;
  }

  private open(): void {
    this.clearTimers();
    this.setStatus(this.attempt === 0 ? "connecting" : "reconnecting");
    const es = this.makeES(`/api/live?client_id=${encodeURIComponent(this.clientId)}`);
    this.es = es;

    es.onopen = () => {
      this.attempt = 0;
      this.setStatus("open");
      this.armHeartbeat();
    };
    const onFrame = (ev: MessageEvent) => {
      if (this.es !== es) return; // a frame from a stream we already left
      this.armHeartbeat();
      let parsed: LiveEvent | null = null;
      try {
        parsed = JSON.parse(ev.data as string) as LiveEvent;
      } catch {
        return;
      }
      if (!parsed || typeof parsed.type !== "string") return;
      this.opts.onEvent?.(parsed);
      if (parsed.type === "hub.bye") this.handleBye(parsed.data);
    };
    es.onmessage = onFrame;
    for (const type of LIVE_EVENT_TYPES) es.addEventListener(type, onFrame);
    es.onerror = () => {
      if (this.es !== es) return;
      // EventSource would auto-reconnect, but we control backoff ourselves so
      // we can also treat a dead-but-open socket (missed heartbeat) the same
      // way, and refresh the session first. Close and schedule our own reconnect.
      this.scheduleReconnect();
    };
  }

  private handleBye(data: unknown): void {
    const reason = String((data as { reason?: unknown } | null)?.reason ?? "");
    const action = byeAction(reason);
    this.opts.onBye?.(reason, action);
    if (action === "stop") {
      this.stopped = true;
      this.generation += 1;
      this.clearTimers();
      if (this.es) {
        this.es.close();
        this.es = null;
      }
      this.setStatus("closed");
    } else if (action === "refresh_reconnect_now") {
      this.attempt = 0;
      this.scheduleReconnect(true);
    } else {
      this.scheduleReconnect();
    }
  }

  private scheduleReconnect(immediate = false): void {
    if (this.stopped) return;
    this.clearTimers();
    if (this.es) {
      this.es.close();
      this.es = null;
    }
    const delay = immediate
      ? 0
      : Math.min(this.opts.maxBackoffMs, this.opts.baseBackoffMs * 2 ** this.attempt);
    this.attempt += 1;
    this.setStatus("reconnecting");
    this.reconnectTimer = setTimeout(() => void this.refreshThenOpen(), delay);
  }

  private async refreshThenOpen(): Promise<void> {
    const gen = this.generation;
    this.reconnectTimer = null;
    try {
      await this.refresh();
    } catch {
      if (gen === this.generation) this.scheduleReconnect();
      return;
    }
    if (this.stopped || gen !== this.generation) return;
    this.open();
  }

  private armHeartbeat(): void {
    if (this.heartbeatTimer) clearTimeout(this.heartbeatTimer);
    this.heartbeatTimer = setTimeout(() => {
      // No frame within the window: the link is dead even if the socket looks
      // open. Force a reconnect.
      this.scheduleReconnect();
    }, this.opts.heartbeatTimeoutMs);
  }

  private clearTimers(): void {
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.heartbeatTimer) {
      clearTimeout(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private setStatus(s: LiveStatus): void {
    if (this.status === s) return;
    this.status = s;
    this.opts.onStatus?.(s);
  }
}

// ---- one channel per tab -------------------------------------------------------------------

export type LiveManager = {
  /** Listen for events. The channel opens with the first listener (when enabled)
   * and closes with the last. Returns the unsubscribe function. */
  subscribe(listener: (event: LiveEvent) => void): () => void;
  /** The gate: rooms enabled AND signed in. Off closes the channel. */
  setEnabled(enabled: boolean): void;
  /** This tab's client id (stable for the page load). */
  clientId(): string;
  getStatus(): LiveStatus;
  onStatus(listener: (status: LiveStatus) => void): () => void;
};

/** One shared channel for a tab. Two components that listen share one stream
 * (extra tabs of the same user count against the 6-per-user cap on the server). */
export function createLiveManager(
  makeChannel: (opts: LiveChannelOptions) => Pick<LiveChannel, "connect" | "close" | "getStatus" | "clientId"> = (
    opts,
  ) => new LiveChannel(opts),
  options: Pick<LiveChannelOptions, "clientId"> = {},
): LiveManager {
  const eventListeners = new Set<(event: LiveEvent) => void>();
  const statusListeners = new Set<(status: LiveStatus) => void>();
  const clientId = options.clientId ?? newClientId();
  let enabled = false;
  let channel: ReturnType<typeof makeChannel> | null = null;
  let lastStatus: LiveStatus = "closed";

  function sync(): void {
    const want = enabled && eventListeners.size > 0;
    if (want && channel === null) {
      channel = makeChannel({
        clientId,
        onEvent: (e) => {
          for (const l of [...eventListeners]) l(e);
        },
        onStatus: (s) => {
          lastStatus = s;
          for (const l of [...statusListeners]) l(s);
        },
      });
      channel.connect();
    } else if (!want && channel !== null) {
      channel.close();
      channel = null;
    }
  }

  return {
    subscribe(listener) {
      eventListeners.add(listener);
      sync();
      return () => {
        eventListeners.delete(listener);
        sync();
      };
    },
    setEnabled(next) {
      enabled = next;
      sync();
    },
    clientId: () => clientId,
    getStatus: () => (channel ? channel.getStatus() : lastStatus),
    onStatus(listener) {
      statusListeners.add(listener);
      return () => {
        statusListeners.delete(listener);
      };
    },
  };
}

/** The tab's one manager. */
export const liveManager: LiveManager = createLiveManager();

/** Fetch the server clock and estimate the offset + round-trip to it.
 *
 * offsetMs is (serverClock - localClock) at the request midpoint: add it to a
 * local Date.now() to get an estimate of the server's clock. rttMs is the
 * measured round-trip. Used so live positions and watch-together sync reference
 * one authoritative clock. */
export async function fetchServerClock(
  fetchImpl: typeof fetch = fetch,
): Promise<{ offsetMs: number; rttMs: number }> {
  const t0 = Date.now();
  const res = await fetchImpl("/api/time", { cache: "no-store" });
  const t1 = Date.now();
  const body = (await res.json()) as { unix_ms: number };
  const rttMs = t1 - t0;
  const localMid = t0 + rttMs / 2;
  return { offsetMs: body.unix_ms - localMid, rttMs };
}
