// Drives the app's video player from the room state (spec 3.2, 3.4, 3.5, 3.7). A
// mirror of the web frontend/lib/room-player-sync.ts on the app's PlayerController
// (src/player/playerController.ts, the `videoController` VideoPlayer builds). All
// time and timers are injected so jest runs it with a fake controller and a manual
// clock. The pure rules (expected position, drift table, report state) are in
// roomSync.ts; this file only glues them to a PlayerController. The native player
// has no autoplay refusal, so the web's `blocked` signal has no source here; a
// player still paused after the room started is retried and reported as buffering
// the same way.

import type { PlayerController } from "@/player/playerController";
import type { RoomStateData } from "./rooms";
import {
  driftAction,
  driftLoopActive,
  expectedPositionMs,
  SEEK_GRACE_MS,
  shouldSendReport,
  SyncReporter,
  DEAD_ZONE_MS,
  type ReportState,
} from "./roomSync";

export type PlayerSyncDeps = {
  controller: Pick<PlayerController, "play" | "pause" | "seek" | "setRate" | "getPosition" | "isPaused" | "on">;
  /** Server clock now, ms (local clock plus the measured offset). */
  serverNow: () => number;
  /** Local monotonic-ish clock, ms (Date.now is fine). */
  now: () => number;
  report: (r: { state: ReportState; has_player: boolean; pos_ms: number }) => void;
  setTimeout: (fn: () => void, ms: number) => unknown;
  clearTimeout: (id: unknown) => void;
  setInterval: (fn: () => void, ms: number) => unknown;
  clearInterval: (id: unknown) => void;
  /** Where the element's clock 0 sits in the source (an HLS encode start; 0 for direct play). */
  offsetSec?: () => number;
  /** Re-request the stream from this source second (the page's onSeekBeforeStart). */
  restartAt?: (sourceSec: number) => void;
  /** True once the first server clock offset exists. Sync waits for it (at most 5 s). */
  clockReady?: () => boolean;
  /** play() did not take (true) or the player is playing again (false). */
  onPlayBlocked?: (blocked: boolean) => void;
  /** How far the rate nudge may leave 1 (default 0.05; a music room passes 0.02). */
  nudgeLimit?: number;
};

const TICK_MS = 250;
const DRIFT_EVERY_MS = 1000;
// A player that is still paused this long after the room's start is waiting for a
// click (autoplay was refused): report it as buffering so nobody is left behind.
const AUTOPLAY_WAIT_MS = 1000;
// A room seek to before the stream's own start (an HLS member resumed at 30 s,
// the room goes back to 10 s) can not be done on the element: it restarts the
// stream there. Within this many seconds of the start the element's clamp to 0
// is close enough.
const RESTART_TOLERANCE_SEC = 1;
// How long a requested restart is trusted before it may be asked for again.
const RESTART_WAIT_MS = 10_000;
// First clock offset: start anyway after this long (every /api/time sample failed).
const CLOCK_WAIT_MS = 5000;
// Cap on how far a hard seek aims ahead to cover its own cost.
const SEEK_LEAD_MAX_MS = 5000;

export class RoomPlayerSync {
  private readonly d: PlayerSyncDeps;
  readonly reporter = new SyncReporter();
  private state: RoomStateData | null = null;
  private startTimer: unknown = null;
  private tickTimer: unknown = null;
  private unsubs: (() => void)[] = [];
  private nudging = false;
  private graceUntil = 0;
  private lastDrift = 0;
  private lastTransition = 0;
  private lastReport: { state: ReportState; atMs: number } | null = null;
  private pausedWhilePlayingSince: number | null = null;
  private autoplayWaiting = false;
  /** The element's own waiting flag (waiting / playing events), not the report label. */
  private waiting = false;
  private blocked = false;
  private ended = false;
  private clockWaitSince: number | null = null;
  private restart: { offset: number; until: number } | null = null;
  // What the last hard seek cost (time spent waiting after it): the next one aims
  // that far ahead so the element lands on the room, not behind it.
  private seekAt: number | null = null;
  private seekWaited = false;
  private seekCostMs = 0;

  constructor(deps: PlayerSyncDeps) {
    this.d = deps;
  }

  /** `catchUp: false` skips the join's catch-up report (a music room changing track keeps
   * its member in the wait-set; only the first start of a client is a join). */
  start(initial: RoomStateData, opts: { catchUp?: boolean } = {}): void {
    const c = this.d.controller;
    this.unsubs.push(
      c.on("buffering", (waiting) => {
        this.waiting = waiting;
        const now = this.d.now();
        this.reporter.setWaiting(waiting, now);
        if (this.seekAt !== null) {
          if (waiting) this.seekWaited = true;
          else if (this.seekWaited) {
            this.seekCostMs = Math.min(SEEK_LEAD_MAX_MS, Math.max(0, now - this.seekAt));
            this.seekAt = null;
          }
        }
      }),
      c.on("ended", () => {
        this.ended = true;
      }),
    );
    this.tickTimer = this.d.setInterval(() => this.tick(), TICK_MS);
    // A join lands on the room's position with a seek of its own making: that is a
    // catch-up, never a buffering hold.
    if (opts.catchUp !== false) this.reporter.beginCatchUp();
    this.state = initial;
    if (this.d.clockReady && !this.d.clockReady()) {
      // The server clock is not measured yet: a position worked out with offset 0
      // would be wrong by the device's clock error. Wait for the first sample.
      this.clockWaitSince = this.d.now();
      return;
    }
    this.apply(initial);
  }

  stop(): void {
    if (this.startTimer !== null) this.d.clearTimeout(this.startTimer);
    if (this.tickTimer !== null) this.d.clearInterval(this.tickTimer);
    this.startTimer = this.tickTimer = null;
    for (const u of this.unsubs) u();
    this.unsubs = [];
    this.setBlocked(false);
    this.d.controller.setRate(1);
  }

  /** The local Play control: only starts the element, at the room's position. Never
   * a room command. */
  playLocal(): void {
    const st = this.state;
    if (st && st.playing && st.hold === null && this.d.serverNow() >= st.anchor_server_ms) {
      this.ended = false;
      this.seekIfOff(expectedPositionMs(st, this.d.serverNow()));
    }
    this.d.controller.play();
  }

  private setBlocked(b: boolean): void {
    if (this.blocked === b) return;
    this.blocked = b;
    this.d.onPlayBlocked?.(b);
  }

  /** A new room state (an event or a snapshot). Called on every rev change. */
  apply(state: RoomStateData): void {
    this.state = state;
    if (this.clockWaitSince !== null) return; // begins with this state once the clock is known
    this.lastTransition = this.d.now();
    this.nudging = false;
    this.ended = false;
    this.restart = null; // a new command has its own target
    this.d.controller.setRate(1);
    if (this.startTimer !== null) {
      this.d.clearTimeout(this.startTimer);
      this.startTimer = null;
    }
    const c = this.d.controller;
    const serverNow = this.d.serverNow();
    if (!state.playing) {
      this.pausedWhilePlayingSince = null;
      this.setBlocked(false);
      c.pause();
      this.seekIfOff(state.anchor_pos_ms);
      return;
    }
    if (serverNow < state.anchor_server_ms) {
      // Scheduled start: wait at the anchor, then go together.
      c.pause();
      this.seekIfOff(state.anchor_pos_ms);
      this.startTimer = this.d.setTimeout(() => {
        this.startTimer = null;
        if (this.state?.rev !== state.rev) return;
        this.seekIfOff(expectedPositionMs(state, this.d.serverNow()));
        this.pausedWhilePlayingSince = this.d.now();
        c.play();
      }, state.anchor_server_ms - serverNow);
      return;
    }
    // Late: go to where the room is now.
    const expected = expectedPositionMs(state, serverNow);
    const off = Math.abs(c.getPosition() * 1000 - expected);
    if (off >= DEAD_ZONE_MS) this.seekIfOff(expected);
    if (off > 2000) this.reporter.beginCatchUp();
    this.pausedWhilePlayingSince = this.d.now();
    c.play();
  }

  private seekIfOff(posMs: number): void {
    if (Math.abs(this.d.controller.getPosition() * 1000 - posMs) >= DEAD_ZONE_MS) {
      this.seekTo(posMs);
    }
  }

  /** Move to `posMs` (source time). The element can not go before its stream's
   * start: for that the stream is restarted at the target instead. */
  private seekTo(posMs: number): void {
    const sec = posMs / 1000;
    const offset = this.d.offsetSec?.() ?? 0;
    if (this.d.restartAt && offset > 0 && sec < offset - RESTART_TOLERANCE_SEC) {
      if (this.restartPending()) return; // already on its way; the drift loop fixes the rest
      this.restart = { offset, until: this.d.now() + RESTART_WAIT_MS };
      this.reporter.beginCatchUp();
      this.d.restartAt(Math.max(0, Math.floor(sec)));
      return;
    }
    this.d.controller.seek(sec);
  }

  private restartPending(): boolean {
    const r = this.restart;
    return r !== null && (this.d.offsetSec?.() ?? 0) === r.offset && this.d.now() < r.until;
  }

  private sendReport(now: number, actualMs: number): void {
    const next = this.reporter.state(now);
    if (shouldSendReport(this.lastReport, next, now)) {
      this.lastReport = { state: next, atMs: now };
      this.d.report({ state: next, has_player: true, pos_ms: Math.round(actualMs) });
    }
  }

  /** One 250 ms tick: the drift loop (once a second) and the report. */
  tick(): void {
    const now = this.d.now();
    const st = this.state;
    const c = this.d.controller;
    if (st === null) return;
    if (this.clockWaitSince !== null) {
      if (this.d.clockReady?.() !== false || now - this.clockWaitSince >= CLOCK_WAIT_MS) {
        this.clockWaitSince = null;
        this.apply(st);
      } else {
        this.sendReport(now, c.getPosition() * 1000);
        return;
      }
    }
    const cur = this.state ?? st;
    const actualMs = c.getPosition() * 1000;
    const expectedMs = expectedPositionMs(cur, this.d.serverNow());
    const started = this.d.serverNow() >= cur.anchor_server_ms;
    const held = cur.hold !== null;
    const paused = c.isPaused();
    const wantPlaying = cur.playing && started && !held;
    if (!paused) this.ended = false;
    // The room is playing and the element is not (a refused play(), or a stream
    // reload paused it): ask again. The browser lets it through once the page has
    // had a click. An ended element is not restarted from 0.
    if (wantPlaying && paused && !this.ended) c.play();
    if (this.blocked && (!wantPlaying || !paused)) this.setBlocked(false);
    // Autoplay refused: still paused after the room started, with nothing buffering.
    if (wantPlaying && paused && !this.ended) {
      if (this.pausedWhilePlayingSince === null) this.pausedWhilePlayingSince = now;
      if (now - this.pausedWhilePlayingSince >= AUTOPLAY_WAIT_MS) {
        this.reporter.setWaiting(true, now - 1000);
        this.autoplayWaiting = true;
      }
    } else if (this.autoplayWaiting && !paused) {
      this.pausedWhilePlayingSince = null;
      this.autoplayWaiting = false;
      this.reporter.setWaiting(this.waiting, now);
    }
    // A requested stream restart has landed (the offset moved) or timed out.
    if (this.restart !== null && !this.restartPending()) {
      this.restart = null;
      this.graceUntil = now + SEEK_GRACE_MS;
    }
    if (this.seekAt !== null && !this.seekWaited && !this.waiting && now - this.seekAt > 1000) {
      this.seekCostMs = 0; // the last hard seek cost nothing
      this.seekAt = null;
    }
    // The loop never runs while the element itself is waiting for data (its real
    // waiting flag, not the report label: a catch-up reports catching_up for the
    // whole wait) or while it is paused.
    const active =
      this.restart === null &&
      driftLoopActive({
        playing: cur.playing && started && !paused,
        held,
        buffering: this.waiting,
        hasPlayer: true,
      });
    if (now - this.lastDrift >= DRIFT_EVERY_MS) {
      this.lastDrift = now;
      const drift = actualMs - expectedMs;
      // Sampled while paused or held too, so a catch-up can end in a quiet room.
      this.reporter.sample(drift, now, now - this.lastTransition);
      const act = active
        ? driftAction(drift, { nudging: this.nudging, inGrace: now < this.graceUntil, nudgeLimit: this.d.nudgeLimit })
        : ({ kind: "none" } as const);
      if (act.kind === "seek") {
        this.seekTo(expectedMs + this.seekCostMs);
        this.graceUntil = now + SEEK_GRACE_MS;
        this.nudging = false;
        c.setRate(1);
        this.reporter.beginCatchUp();
        if (this.restart === null) {
          this.seekAt = now;
          this.seekWaited = false;
        }
      } else if (act.kind === "rate") {
        this.nudging = true;
        c.setRate(act.rate);
      } else if (act.kind === "restore") {
        this.nudging = false;
        c.setRate(1);
      }
    }
    this.sendReport(now, actualMs);
  }
}
