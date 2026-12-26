// Pure sync logic for Watch Together (app). A line-for-line mirror of the web
// frontend/lib/room-sync.ts: no React, no timers, every function takes the time it
// needs, so jest runs it against the shared vectors in docs/room-sync-vectors.json
// (the same file the backend and the web read). Numbers are integer milliseconds
// unless a name says otherwise. Spec sections 3.2, 3.4 and 3.5.

export const LEAD_MS = 1200;
export const OFFSET_RTT_MAX_MS = 2000;
export const OFFSET_EMA = 0.3;
export const DEAD_ZONE_MS = 150;
export const DEAD_ZONE_EXIT_MS = 80;
export const HARD_SEEK_MS = 2000;
export const SEEK_GRACE_MS = 3000;
export const NUDGE_MIN = 0.95;
export const NUDGE_MAX = 1.05;
export const BUFFERING_DEBOUNCE_MS = 400;
export const CATCHUP_QUIET_MS = 1000;
export const TRANSITION_QUIET_MS = 5000;
/** Music rooms: the rate nudge is limited to +/-2 % (spec A4.2). */
export const MUSIC_NUDGE_LIMIT = 0.02;
/** Music rooms: the next track is requested and buffered from this long before the handover. */
export const PRELOAD_LEAD_MS = 10_000;

// ---- clock and position -----------------------------------------------------------

export type RoomClockState = {
  playing: boolean;
  anchor_pos_ms: number;
  anchor_server_ms: number;
};

/** Where the room is at server time `serverNowMs`. Paused: the anchor. Playing:
 * the anchor plus the time since the scheduled start (never before it, so a
 * client that hears a `play` early waits for the lead). */
export function expectedPositionMs(state: RoomClockState, serverNowMs: number): number {
  if (!state.playing) return state.anchor_pos_ms;
  return state.anchor_pos_ms + Math.max(0, serverNowMs - state.anchor_server_ms);
}

export type OffsetSample = { rttMs: number; offsetMs: number };

/** The best offset (server clock minus local clock) from a set of /api/time
 * samples: drop any sample with a round trip over 2 s, keep the lowest round trip
 * (the least asymmetric one). Null when nothing is usable. */
export function estimateOffset(samples: readonly OffsetSample[]): number | null {
  let best: OffsetSample | null = null;
  for (const s of samples) {
    if (!(s.rttMs <= OFFSET_RTT_MAX_MS) || !Number.isFinite(s.offsetMs)) continue;
    if (best === null || s.rttMs < best.rttMs) best = s;
  }
  return best === null ? null : best.offsetMs;
}

/** EMA 0.3 across re-measurements; the first measurement is taken as is. */
export function smoothOffset(prev: number | null, next: number): number {
  return prev === null ? next : prev + OFFSET_EMA * (next - prev);
}

// ---- drift ------------------------------------------------------------------------

export type DriftCtx = {
  /** The rate is currently nudged (hysteresis: keep going until inside 80 ms). */
  nudging: boolean;
  /** Inside the 3 s after a hard seek: no correction at all. */
  inGrace: boolean;
  /** How far the rate may leave 1 (default 0.05; a music room passes MUSIC_NUDGE_LIMIT). */
  nudgeLimit?: number;
};

export type DriftAction =
  | { kind: "none" }
  | { kind: "rate"; rate: number }
  | { kind: "restore" }
  | { kind: "seek" };

/** What to do about `driftMs` (actual minus expected; positive means ahead). */
export function driftAction(driftMs: number, ctx: DriftCtx): DriftAction {
  if (ctx.inGrace) return { kind: "none" };
  const mag = Math.abs(driftMs);
  if (mag > HARD_SEEK_MS) return { kind: "seek" };
  if (ctx.nudging) {
    if (mag < DEAD_ZONE_EXIT_MS) return { kind: "restore" };
  } else if (mag < DEAD_ZONE_MS) {
    return { kind: "none" };
  }
  const lim = ctx.nudgeLimit ?? NUDGE_MAX - 1;
  const rate = Math.min(1 + lim, Math.max(1 - lim, 1 - driftMs / 1000 / 5));
  return { kind: "rate", rate };
}

// ---- music handover (spec A4.2) -------------------------------------------------------

export type HandoverState = RoomClockState & {
  /** The playing item's length. */
  durationMs: number;
  /** A hold is on: the room is waiting for a member. */
  held: boolean;
};

/** The server time at which a music room moves to its next item, or null. Mirror of the
 * server's `room_clock.handover_at`, checked against `handover_at` in the shared vectors:
 * `anchor_server_ms + (duration - anchor_pos)`, only while playing, not held, with a next
 * item and a known duration. A pause, a hold or an emptied queue cancel it. */
export function handoverAt(state: HandoverState, hasNext: boolean): number | null {
  if (!hasNext || !state.playing || state.held || state.durationMs <= 0) return null;
  return state.anchor_server_ms + Math.max(0, state.durationMs - state.anchor_pos_ms);
}

/** The state the room reaches at the boundary: the next item from 0, playing, anchored at
 * the boundary itself (never at `nowMs`). Null when the handover is not due. */
export function applyHandover(
  state: HandoverState & { rev: number },
  hasNext: boolean,
  nextDurationMs: number,
  nowMs: number,
): (HandoverState & { rev: number }) | null {
  const at = handoverAt(state, hasNext);
  if (at === null || nowMs < at) return null;
  return { ...state, rev: state.rev + 1, playing: true, anchor_pos_ms: 0, anchor_server_ms: at, durationMs: nextDurationMs, held: false };
}

/** The correction loop never runs while paused, held, buffering or without a
 * player. */
export function driftLoopActive(s: {
  playing: boolean;
  held: boolean;
  buffering: boolean;
  hasPlayer: boolean;
}): boolean {
  return s.playing && !s.held && !s.buffering && s.hasPlayer;
}

// ---- what this client reports to the server -----------------------------------------

export type ReportState = "ready" | "buffering" | "catching_up";

/** Decides `ready` / `buffering` / `catching_up` (spec 3.4). Buffering is
 * reported only after 400 ms of waiting; a catch-up of the client's own making
 * (join seek, recovery from behind or away, a hard seek, or a drift over 2 s
 * outside the 5 s after a room transition) is reported as `catching_up`, never
 * `buffering`, so it can not hold the room. It ends once the client has been
 * inside the 150 ms dead zone for a full second. */
export class SyncReporter {
  private waitingSince: number | null = null;
  private catchingUp = false;
  private quietSince: number | null = null;

  /** Start (or restart) a catch-up. */
  beginCatchUp(): void {
    this.catchingUp = true;
    this.quietSince = null;
  }

  /** The player started or stopped waiting for data. */
  setWaiting(waiting: boolean, nowMs: number): void {
    if (waiting) {
      if (this.waitingSince === null) this.waitingSince = nowMs;
    } else {
      this.waitingSince = null;
    }
  }

  /** One drift sample per second while the loop runs. `sinceTransitionMs` is the
   * time since the last room command, hold or resume reached this client. */
  sample(driftMs: number, nowMs: number, sinceTransitionMs: number): void {
    const mag = Math.abs(driftMs);
    if (!this.catchingUp) {
      if (mag > HARD_SEEK_MS && sinceTransitionMs > TRANSITION_QUIET_MS) this.beginCatchUp();
      return;
    }
    if (mag < DEAD_ZONE_MS) {
      if (this.quietSince === null) this.quietSince = nowMs;
      if (nowMs - this.quietSince >= CATCHUP_QUIET_MS) {
        this.catchingUp = false;
        this.quietSince = null;
      }
    } else {
      this.quietSince = null;
    }
  }

  isCatchingUp(): boolean {
    return this.catchingUp;
  }

  state(nowMs: number): ReportState {
    if (this.catchingUp) return "catching_up";
    if (this.waitingSince !== null && nowMs - this.waitingSince >= BUFFERING_DEBOUNCE_MS) {
      return "buffering";
    }
    return "ready";
  }
}

/** A report is sent when the state changed, or when an unchanged state has not
 * been confirmed for `keepAliveMs`. */
export function shouldSendReport(
  prev: { state: ReportState; atMs: number } | null,
  next: ReportState,
  nowMs: number,
  keepAliveMs = 15000,
): boolean {
  return prev === null || prev.state !== next || nowMs - prev.atMs >= keepAliveMs;
}

/** Room events carry a revision. A gap (an event more than one ahead of the last
 * applied) or a stale one decides what the client does with it. */
export function revAction(lastRev: number | null, eventRev: number): "apply" | "ignore" | "snapshot" {
  if (lastRev === null) return "snapshot";
  if (eventRev <= lastRev) return "ignore";
  if (eventRev > lastRev + 1) return "snapshot";
  return "apply";
}
