// The phone's engine for a music room (Range E, spec v2.1 A4.2). It drives react-native-track-player
// through a small `RoomMusicPlayer` interface (the driver wraps the real library; jest passes a fake),
// and keeps the NATIVE queue at exactly two items: the room's current track and the next one. The
// track change at the end of a track is then the player's own gapless transition, with no JS in the
// way, so it survives a screen that is off and a JS thread that is throttled. This file only does the
// bookkeeping around it: it tops the native queue up from the room's queue (the last snapshot is
// enough, no event is needed), notices that the native player moved on, and starts a new RoomPlayerSync
// for the new track from the boundary (no join-style catch-up: a member still loading the next track
// holds the room like anyone else). A TV member has no player: it reports `has_player: false`, never
// touches the player, and never joins the wait-set.
//
// The app being backgrounded does nothing here (the audio keeps playing natively); when it comes back
// to the foreground the engine re-applies the room's state, which seeks if the member drifted.

import { PlayerEmitter, type PlayerController } from "@/player/playerController";
import { RoomPlayerSync } from "./roomPlayerSync";
import { MUSIC_NUDGE_LIMIT, type ReportState } from "./roomSync";
import type { QueueItem, RoomStateData } from "./rooms";

/** One playable track for the native player. */
export type RoomTrack = { id: string; url: string; title: string; artist?: string; artwork?: string; durationSec?: number };

/** The part of react-native-track-player the engine uses (declared here: no native import). */
export interface RoomMusicPlayer {
  /** Replace the native queue and make its first item active (not playing yet). */
  setQueue(tracks: RoomTrack[]): Promise<void>;
  /** Add one track at the end of the native queue. */
  appendTrack(track: RoomTrack): Promise<void>;
  /** Remove every native queue item after the first. */
  removeAfterFirst(): Promise<void>;
  /** Remove the first native queue item (the one that just finished). */
  removeFirst(): Promise<void>;
  play(): Promise<void>;
  pause(): Promise<void>;
  seekTo(sec: number): Promise<void>;
  setRate(rate: number): Promise<void>;
  /** Ids of the native queue, in order. */
  queueIds(): Promise<string[]>;
  /** The id of the item the native player is on, or null. */
  activeId(): Promise<string | null>;
  position(): Promise<number>;
  state(): Promise<"playing" | "paused" | "buffering" | "idle">;
}

export type RoomMusicDeps = {
  player: RoomMusicPlayer;
  /** Stream URL and labels for a media file id (the driver asks /api/stream/start). */
  resolveTrack: (mediaFileId: string) => Promise<RoomTrack | null>;
  /** False on a TV: no audio, `has_player: false`. */
  hasPlayer: boolean;
  serverNow: () => number;
  now: () => number;
  report: (r: { state: ReportState; has_player: boolean; pos_ms: number }) => void;
  setTimeout: (fn: () => void, ms: number) => unknown;
  clearTimeout: (id: unknown) => void;
  setInterval: (fn: () => void, ms: number) => unknown;
  clearInterval: (id: unknown) => void;
  clockReady?: () => boolean;
};

const TICK_MS = 250;

/** The queue item that follows `currentId` in `queue` (by order, not by the `current` flag, which
 * is stale once the native player has moved on without an event), skipping rows with no file. A
 * hidden row (a library this member cannot see) stops the search: the room plays it next, so the
 * native queue must not run on to the visible item behind it. */
export function nextAfter(queue: readonly QueueItem[], currentId: string | null): QueueItem | null {
  const at = queue.findIndex((q) => q.media_file_id === currentId);
  if (at < 0) return null;
  for (let i = at + 1; i < queue.length; i += 1) {
    if (queue[i].hidden) return null;
    if (queue[i].media_file_id) return queue[i];
  }
  return null;
}

export class RoomMusicEngine {
  private readonly d: RoomMusicDeps;
  private state: RoomStateData | null = null;
  private queue: readonly QueueItem[] = [];
  private cur: string | null = null;
  private sync: RoomPlayerSync | null = null;
  private syncRev: number | null = null;
  private pos = 0;
  private playing = false;
  private buffering = false;
  private emitter = new PlayerEmitter();
  private tickTimer: unknown = null;
  private joined = false;
  private busy: Promise<void> = Promise.resolve();
  private stopped = false;
  /** The playing item is one this member cannot see: the state names no file. Nothing plays and
   * nothing is requested; the next visible item starts when the server's `load` for it arrives. */
  private hidden = false;
  private cold = false;

  constructor(deps: RoomMusicDeps) {
    this.d = deps;
  }

  /** The controller RoomPlayerSync drives: cached position and state, commands go to the player. */
  private controller(): Pick<PlayerController, "play" | "pause" | "seek" | "setRate" | "getPosition" | "isPaused" | "on"> {
    return {
      play: () => void this.d.player.play().catch(() => undefined),
      pause: () => void this.d.player.pause().catch(() => undefined),
      seek: (sec) => {
        this.pos = sec;
        void this.d.player.seekTo(sec).catch(() => undefined);
      },
      setRate: (r) => void this.d.player.setRate(r).catch(() => undefined),
      getPosition: () => this.pos,
      isPaused: () => !this.playing,
      on: (event, handler) => this.emitter.on(event, handler),
    };
  }

  start(state: RoomStateData, queue: readonly QueueItem[]): void {
    this.state = state;
    this.queue = queue;
    if (!this.d.hasPlayer) {
      this.d.report({ state: "ready", has_player: false, pos_ms: 0 });
      return;
    }
    this.tickTimer = this.d.setInterval(() => void this.tick(), TICK_MS);
    this.enqueue(() => this.follow());
  }

  update(state: RoomStateData, queue: readonly QueueItem[]): void {
    this.state = state;
    this.queue = queue;
    if (!this.d.hasPlayer || this.stopped) return;
    this.enqueue(() => this.follow());
  }

  /** The app came back to the foreground (or went away): the audio never stopped, but the clock
   * may have drifted while JS was throttled, so the state is applied again. */
  appState(next: "active" | "background" | "inactive" | "unknown" | "extension"): void {
    if (next !== "active" || !this.d.hasPlayer || this.stopped) return;
    this.enqueue(async () => {
      if (this.state && this.sync) this.sync.apply(this.state);
      await this.topUp();
    });
  }

  stop(): void {
    this.stopped = true;
    if (this.tickTimer !== null) this.d.clearInterval(this.tickTimer);
    this.tickTimer = null;
    this.sync?.stop();
    this.sync = null;
    if (this.d.hasPlayer) {
      void this.d.player.pause().catch(() => undefined);
      this.d.report({ state: "ready", has_player: false, pos_ms: 0 });
    }
  }

  /** Wait for queued work (tests). */
  idle(): Promise<void> {
    return this.busy;
  }

  private enqueue(fn: () => Promise<void>): void {
    this.busy = this.busy.then(fn).catch(() => undefined);
  }

  // ---- following the room ------------------------------------------------------------------------
  private async follow(): Promise<void> {
    const st = this.state;
    if (!st || this.stopped) return;
    if (st.media_file_id === null) {
      await this.skipHidden(st);
      return;
    }
    if (this.cur !== st.media_file_id) {
      const t = await this.d.resolveTrack(st.media_file_id);
      if (!t) return;
      await this.d.player.setQueue([t]);
      this.cur = st.media_file_id;
      this.hidden = false;
      this.startSync(st);
    } else if (this.sync && st.rev !== this.syncRev) {
      this.syncRev = st.rev;
      this.sync.apply(st);
    }
    await this.topUp();
  }

  /** The state names no file: the playing item is hidden from this member. Silence the native
   * player, leave the wait-set and ask for nothing. A state at or below the rev already played is a
   * stale re-delivery. */
  private async skipHidden(st: RoomStateData): Promise<void> {
    if (this.hidden) return;
    if (this.cur !== null && this.syncRev !== null && st.rev <= this.syncRev) return;
    this.hidden = true;
    this.cold = true;
    this.syncRev = st.rev;
    this.sync?.stop();
    this.sync = null;
    this.cur = null;
    await this.d.player.pause();
    await this.d.player.removeAfterFirst();
    this.d.report({ state: "ready", has_player: false, pos_ms: 0 });
  }

  private startSync(state: RoomStateData): void {
    this.sync?.stop();
    const sync = new RoomPlayerSync({
      controller: this.controller(),
      serverNow: this.d.serverNow,
      now: this.d.now,
      report: (r) => this.d.report(r),
      setTimeout: this.d.setTimeout,
      clearTimeout: this.d.clearTimeout,
      setInterval: this.d.setInterval,
      clearInterval: this.d.clearInterval,
      clockReady: this.d.clockReady,
      nudgeLimit: MUSIC_NUDGE_LIMIT,
    });
    this.sync = sync;
    this.syncRev = state.rev;
    // Only the first start is a join's catch-up, and a start after a hidden item (this member had no
    // player in the wait-set for it); a later track change is an ordinary room transition.
    sync.start(state, { catchUp: !this.joined || this.cold });
    this.cold = false;
    this.joined = true;
  }

  /** The native queue is [current, next] and nothing else. */
  private async topUp(): Promise<void> {
    const cur = this.cur;
    if (cur === null) return;
    // The room state names the next item only while it is about the track playing now. After the
    // native player moved on by itself the state is still the old one (its `load` has not arrived),
    // so the next item then comes from the queue's order.
    const st = this.state;
    const wanted =
      st && st.media_file_id === cur ? (st.next_media_file_id ?? null) : (nextAfter(this.queue, cur)?.media_file_id ?? null);
    const ids = await this.d.player.queueIds();
    const have = ids[1] ?? null;
    if (ids.length > 2 || (have !== null && have !== wanted)) await this.d.player.removeAfterFirst();
    const after = (await this.d.player.queueIds())[1] ?? null;
    if (wanted !== null && after === null) {
      const t = await this.d.resolveTrack(wanted);
      if (t) await this.d.player.appendTrack(t);
    }
  }

  // ---- polling the native player ---------------------------------------------------------------------
  /** One 250 ms poll: position and state for the sync loop, and the native track change. */
  async tick(): Promise<void> {
    if (this.stopped) return;
    const p = this.d.player;
    const [pos, st, active] = await Promise.all([p.position(), p.state(), p.activeId()]);
    this.pos = pos;
    this.playing = st === "playing";
    const waiting = st === "buffering";
    if (waiting !== this.buffering) {
      this.buffering = waiting;
      this.emitter.emit("buffering", waiting);
    }
    if (active !== null && this.cur !== null && active !== this.cur) await this.nativeAdvanced(active);
  }

  /** The native player went to the next queued track on its own: that is the handover. */
  private async nativeAdvanced(active: string): Promise<void> {
    const st = this.state;
    if (!st) return;
    const at = st.handover_at_ms ?? this.d.serverNow();
    this.cur = active;
    // The room's next state from the boundary, without a rev of its own: the server's `load` event
    // (rev + 1) follows and re-anchors it.
    const predicted: RoomStateData = {
      ...st,
      media_file_id: active,
      playing: true,
      anchor_pos_ms: 0,
      anchor_server_ms: at,
      hold: null,
      next_media_file_id: nextAfter(this.queue, active)?.media_file_id ?? null,
      handover_at_ms: null,
    };
    this.startSync(predicted);
    await this.d.player.removeFirst();
    await this.topUp();
  }
}
