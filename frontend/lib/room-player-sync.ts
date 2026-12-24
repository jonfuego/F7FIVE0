// Drives one player from the room state (spec 3.2, 3.4, 3.5, 3.7). All time and
// timers are injected so node:test runs it with a fake controller and a manual
// clock. The pure rules (expected position, drift table, report state) are in
// room-sync.ts; this file only glues them to a PlayerController.

import type { PlayerController } from "./playerController.ts";
import type { RoomStateData } from "./rooms.ts";
import {
  driftAction,
  driftLoopActive,
  expectedPositionMs,
  SEEK_GRACE_MS,
  shouldSendReport,
  SyncReporter,
  DEAD_ZONE_MS,
  type ReportState,
} from "./room-sync.ts";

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
};

const TICK_MS = 250;
const DRIFT_EVERY_MS = 1000;
// A player that is still paused this long after the room's start is waiting for a
// click (autoplay was refused): report it as buffering so nobody is left behind.
const AUTOPLAY_WAIT_MS = 1000;

export class RoomPlayerSync {
  private readonly d: PlayerSyncDeps;
  readonly reporter = new SyncReporter();
  private state: RoomStateData | null = null;
  private startTimer: unknown = null;
  private tickTimer: unknown = null;
  private unsubBuffering: (() => void) | null = null;
  private nudging = false;
  private graceUntil = 0;
  private lastDrift = 0;
  private lastTransition = 0;
  private lastReport: { state: ReportState; atMs: number } | null = null;
  private pausedWhilePlayingSince: number | null = null;

  constructor(deps: PlayerSyncDeps) {
    this.d = deps;
  }

  start(initial: RoomStateData): void {
    this.unsubBuffering = this.d.controller.on("buffering", (waiting) => {
      this.reporter.setWaiting(waiting, this.d.now());
    });
    this.tickTimer = this.d.setInterval(() => this.tick(), TICK_MS);
    // A join lands on the room's position with a seek of its own making: that is a
    // catch-up, never a buffering hold.
    this.reporter.beginCatchUp();
    this.apply(initial);
  }

  stop(): void {
    if (this.startTimer !== null) this.d.clearTimeout(this.startTimer);
    if (this.tickTimer !== null) this.d.clearInterval(this.tickTimer);
    this.startTimer = this.tickTimer = null;
    this.unsubBuffering?.();
    this.unsubBuffering = null;
    this.d.controller.setRate(1);
  }

  /** A new room state (an event or a snapshot). Called on every rev change. */
  apply(state: RoomStateData): void {
    this.state = state;
    this.lastTransition = this.d.now();
    this.nudging = false;
    this.d.controller.setRate(1);
    if (this.startTimer !== null) {
      this.d.clearTimeout(this.startTimer);
      this.startTimer = null;
    }
    const c = this.d.controller;
    const serverNow = this.d.serverNow();
    if (!state.playing) {
      this.pausedWhilePlayingSince = null;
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
      this.d.controller.seek(posMs / 1000);
    }
  }

  /** One 250 ms tick: the drift loop (once a second) and the report. */
  tick(): void {
    const now = this.d.now();
    const st = this.state;
    const c = this.d.controller;
    if (st === null) return;
    const actualMs = c.getPosition() * 1000;
    const expectedMs = expectedPositionMs(st, this.d.serverNow());
    const started = this.d.serverNow() >= st.anchor_server_ms;
    const held = st.hold !== null;
    // Autoplay refused: still paused after the room started, with nothing buffering.
    if (st.playing && started && c.isPaused() && !held) {
      if (this.pausedWhilePlayingSince === null) this.pausedWhilePlayingSince = now;
      if (now - this.pausedWhilePlayingSince >= AUTOPLAY_WAIT_MS) this.reporter.setWaiting(true, now - 1000);
    } else if (this.pausedWhilePlayingSince !== null && !c.isPaused()) {
      this.pausedWhilePlayingSince = null;
      this.reporter.setWaiting(false, now);
    }
    const active = driftLoopActive({
      playing: st.playing && started,
      held,
      buffering: this.reporter.state(now) === "buffering",
      hasPlayer: true,
    });
    if (now - this.lastDrift >= DRIFT_EVERY_MS) {
      this.lastDrift = now;
      const drift = actualMs - expectedMs;
      // Sampled while paused or held too, so a catch-up can end in a quiet room.
      this.reporter.sample(drift, now, now - this.lastTransition);
      const act = active
        ? driftAction(drift, { nudging: this.nudging, inGrace: now < this.graceUntil })
        : ({ kind: "none" } as const);
      if (act.kind === "seek") {
        c.seek(expectedMs / 1000);
        this.graceUntil = now + SEEK_GRACE_MS;
        this.nudging = false;
        c.setRate(1);
        this.reporter.beginCatchUp();
      } else if (act.kind === "rate") {
        this.nudging = true;
        c.setRate(act.rate);
      } else if (act.kind === "restore") {
        this.nudging = false;
        c.setRate(1);
      }
    }
    const next = this.reporter.state(now);
    if (shouldSendReport(this.lastReport, next, now)) {
      this.lastReport = { state: next, atMs: now };
      this.d.report({ state: next, has_player: true, pos_ms: Math.round(actualMs) });
    }
  }
}
