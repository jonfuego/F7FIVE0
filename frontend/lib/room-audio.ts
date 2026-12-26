// The room-driven audio engine for music rooms (Range E, spec v2.1 A4.2). Two audio
// slots: the one that plays the room's current track and one that holds the next, so the
// next track is requested and buffered ahead of time and starts on this client's own clock
// at the handover. Every track is driven by a RoomPlayerSync (the same rules as a video
// room: drift table, buffering reports, catch-up), with the rate nudge limited to +/-2 %.
//
// The boundary comes from the room state (`handover_at_ms`, `next_media_file_id`), never
// from a counter in this file. `PRELOAD_LEAD_MS` before it the idle slot loads the next
// track; a moment before it the slots swap and a new RoomPlayerSync schedules the start AT
// the boundary (a scheduled start, like any play). The server's own `load` event then
// arrives for the track already playing and only re-anchors it. A pause, a hold or a queue
// edit that reaches us before the boundary cancels or redoes all of this because the state
// no longer names that boundary.
//
// All time, timers, the audio elements and the stream lookup are injected, so node:test
// drives it with fake elements and a manual clock.

import { videoElementController, type PlayerController } from "./playerController.ts";
import { RoomPlayerSync } from "./room-player-sync.ts";
import { MUSIC_NUDGE_LIMIT, PRELOAD_LEAD_MS, type ReportState } from "./room-sync.ts";
import type { QueueItem, RoomStateData } from "./rooms.ts";

export type StreamInfo = { url: string; mode: "direct" | "hls" };

/** The part of HTMLAudioElement the engine uses. */
export type AudioLike = {
  src: string;
  currentTime: number;
  paused: boolean;
  playbackRate: number;
  preservesPitch?: boolean;
  preload?: string;
  play(): Promise<void> | void;
  pause(): void;
  addEventListener(type: string, handler: () => void): void;
  removeEventListener(type: string, handler: () => void): void;
};

export type RoomAudioDeps = {
  createAudio: () => AudioLike;
  /** Ask the server for this track's stream (`/api/stream/start`). */
  resolveStream: (mediaFileId: string) => Promise<StreamInfo>;
  /** Point an element at a stream (a direct URL, or hls.js for transcoded audio). */
  attach: (el: AudioLike, stream: StreamInfo) => void;
  detach: (el: AudioLike) => void;
  serverNow: () => number;
  now: () => number;
  report: (r: { state: ReportState; has_player: boolean; pos_ms: number }) => void;
  setTimeout: (fn: () => void, ms: number) => unknown;
  clearTimeout: (id: unknown) => void;
  setInterval: (fn: () => void, ms: number) => unknown;
  clearInterval: (id: unknown) => void;
  clockReady?: () => boolean;
  onPlayBlocked?: (blocked: boolean) => void;
  onNowPlaying?: (item: QueueItem | null) => void;
  /** How long before the boundary the next track is requested (default PRELOAD_LEAD_MS). */
  preloadLeadMs?: number;
};

type Slot = { el: AudioLike; ctl: PlayerController & { dispose: () => void }; id: string | null; attached: boolean };

const TICK_MS = 250;
/** The slots swap this long before the boundary, so the new track's start is a scheduled one. */
export const PROMOTE_LEAD_MS = 300;
/** The old element is paused this long after the boundary (it normally ended on its own). */
export const RETIRE_MS = 250;

export class RoomAudioEngine {
  private readonly d: RoomAudioDeps;
  private readonly slots: [Slot, Slot];
  private cur: Slot | null = null;
  private sync: RoomPlayerSync | null = null;
  private syncRev: number | null = null;
  private state: RoomStateData | null = null;
  private queue: readonly QueueItem[] = [];
  private tickTimer: unknown = null;
  private retireTimer: unknown = null;
  private handoverFor: number | null = null;
  private joined = false;
  /** The playing item is one this member cannot see: the state names no file, so there is
   * nothing to request or play. The room clock keeps running; the next visible item
   * starts on it (preloaded when the state names it, a cold catch-up otherwise). */
  private hidden = false;
  private cold = false;

  constructor(deps: RoomAudioDeps) {
    this.d = deps;
    this.slots = [this.makeSlot(), this.makeSlot()];
  }

  private makeSlot(): Slot {
    const el = this.d.createAudio();
    el.preload = "auto";
    el.preservesPitch = true;
    const ctl = videoElementController(() => el as unknown as HTMLMediaElement, () => 0);
    return { el, ctl, id: null, attached: false };
  }

  private idleSlot(): Slot {
    return this.cur === this.slots[0] ? this.slots[1] : this.slots[0];
  }

  /** The elements, for the component to mount (they need to be in the document to play in a
   * background tab, and keep their autoplay permission across tracks). */
  elements(): AudioLike[] {
    return [this.slots[0].el, this.slots[1].el];
  }

  start(state: RoomStateData, queue: readonly QueueItem[]): void {
    this.tickTimer = this.d.setInterval(() => this.tick(), TICK_MS);
    this.update(state, queue);
  }

  /** The room changed (a state event, a queue event or a snapshot). */
  update(state: RoomStateData, queue: readonly QueueItem[]): void {
    this.state = state;
    this.queue = queue;
    const id = state.media_file_id;
    if (id === null) {
      this.skipHidden(state);
    } else if (this.cur === null || this.cur.id !== id) {
      this.switchTo(id, state);
    } else if (state.rev !== this.syncRev) {
      this.syncRev = state.rev;
      this.sync?.apply(state);
    }
    this.d.onNowPlaying?.(queue.find((q) => q.current) ?? null);
  }

  /** The state names no file: the playing item is hidden from this member. Silence the
   * player, leave the wait-set (a member with no player never holds the room) and ask
   * for nothing. A state at or below the rev already played is a stale re-delivery. */
  private skipHidden(state: RoomStateData): void {
    if (this.hidden) return;
    if (this.cur !== null && this.syncRev !== null && state.rev <= this.syncRev) return;
    this.hidden = true;
    this.cold = true;
    this.syncRev = state.rev;
    this.stopSync();
    if (this.retireTimer !== null) {
      this.d.clearTimeout(this.retireTimer);
      this.retireTimer = null;
    }
    const old = this.cur;
    this.cur = null;
    this.handoverFor = null;
    if (old) {
      old.el.pause();
      this.d.detach(old.el);
      old.id = null;
      old.attached = false;
    }
    this.d.report({ state: "ready", has_player: false, pos_ms: 0 });
  }

  stop(): void {
    if (this.tickTimer !== null) this.d.clearInterval(this.tickTimer);
    if (this.retireTimer !== null) this.d.clearTimeout(this.retireTimer);
    this.tickTimer = this.retireTimer = null;
    this.stopSync();
    for (const s of this.slots) {
      s.el.pause();
      this.d.detach(s.el);
      s.ctl.dispose();
      s.id = null;
      s.attached = false;
    }
    this.cur = null;
    this.d.onNowPlaying?.(null);
    // No player any more: out of the wait-set at once.
    this.d.report({ state: "ready", has_player: false, pos_ms: 0 });
  }

  /** The local Play control (autoplay was refused). Never a room command. */
  playLocal(): void {
    this.sync?.playLocal();
  }

  // ---- slots ---------------------------------------------------------------------------
  private loadInto(slot: Slot, id: string): void {
    slot.el.pause();
    this.d.detach(slot.el);
    slot.id = id;
    slot.attached = false;
    void this.d.resolveStream(id).then(
      (stream) => {
        if (slot.id !== id) return;
        this.d.attach(slot.el, stream);
        slot.attached = true;
      },
      () => {
        /* no stream: the drift loop keeps asking play(); the member reads as buffering */
      },
    );
  }

  /** A server-driven change of track (`next`, a removed playing item, a load, a join). */
  private switchTo(id: string, state: RoomStateData): void {
    const idle = this.idleSlot();
    const old = this.cur;
    const target = idle;
    if (target.id !== id) this.loadInto(target, id);
    this.stopSync();
    if (this.retireTimer !== null) {
      this.d.clearTimeout(this.retireTimer);
      this.retireTimer = null;
    }
    this.cur = target;
    this.handoverFor = null;
    this.hidden = false;
    if (old && old !== target) old.el.pause();
    this.startSync(state);
  }

  private startSync(state: RoomStateData): void {
    const slot = this.cur;
    if (slot === null) return;
    const sync = new RoomPlayerSync({
      controller: slot.ctl,
      serverNow: this.d.serverNow,
      now: this.d.now,
      report: (r) => this.d.report(r),
      setTimeout: this.d.setTimeout,
      clearTimeout: this.d.clearTimeout,
      setInterval: this.d.setInterval,
      clearInterval: this.d.clearInterval,
      clockReady: this.d.clockReady,
      onPlayBlocked: this.d.onPlayBlocked,
      nudgeLimit: MUSIC_NUDGE_LIMIT,
    });
    this.sync = sync;
    this.syncRev = state.rev;
    // Only the join is a catch-up of our own making, and a start after a hidden item (no
    // player was in the room's wait-set for it). A track change keeps this member in the
    // wait-set: still loading at the boundary, it holds the room like anyone else.
    sync.start(state, { catchUp: !this.joined || this.cold });
    this.cold = false;
    this.joined = true;
  }

  private stopSync(): void {
    this.sync?.stop();
    this.sync = null;
  }

  // ---- preload and the handover on this client's own clock -------------------------------
  tick(): void {
    const st = this.state;
    if (st === null || (this.cur === null && !this.hidden)) return;
    const nextId = st.next_media_file_id ?? null;
    const at = st.handover_at_ms ?? null;
    // Handed over for this boundary: the state is still the old one until the server's `load`.
    if (nextId === null || at === null || this.handoverFor === at) return;
    const now = this.d.serverNow();
    const idle = this.idleSlot();
    if (now >= at - (this.d.preloadLeadMs ?? PRELOAD_LEAD_MS) && idle.id !== nextId) this.loadInto(idle, nextId);
    if (now >= at - PROMOTE_LEAD_MS && this.handoverFor !== at && idle.id === nextId && idle.attached) {
      this.handover(st, idle, at);
    }
  }

  private handover(st: RoomStateData, next: Slot, at: number): void {
    const old = this.cur;
    this.handoverFor = at;
    // The room's own next state, from the boundary, without a rev of its own: the server's
    // `load` event (rev + 1) follows and only re-anchors it.
    const predicted: RoomStateData = {
      ...st,
      media_file_id: next.id,
      playing: true,
      anchor_pos_ms: 0,
      anchor_server_ms: at,
      hold: null,
      next_media_file_id: null,
      handover_at_ms: null,
    };
    this.stopSync();
    this.cur = next;
    this.hidden = false;
    this.cold = false;                 // preloaded: a scheduled start, not a cold one
    this.startSync(predicted);
    if (old) {
      const wait = Math.max(0, at - this.d.serverNow()) + RETIRE_MS;
      this.retireTimer = this.d.setTimeout(() => {
        this.retireTimer = null;
        if (old !== this.cur) old.el.pause();
      }, wait);
    }
  }
}
