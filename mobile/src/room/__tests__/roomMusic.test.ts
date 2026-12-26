// jest: music rooms on the phone (Range E). The handover rows of the shared vectors, the room music
// engine against a fake native player that behaves like react-native-track-player's queue (the native
// player moves to the next queued item by itself, gaplessly), the queue session actions and the view
// rules. Negative controls: an engine that never tops up the native queue must fail the handover scenario,
// and a handoverAt that ignores a pause must fail the vectors.
import { readFileSync } from "fs";
import { join } from "path";

import { RoomMusicEngine, nextAfter, type RoomMusicDeps, type RoomMusicPlayer, type RoomTrack } from "../roomMusic";
import { applyHandover, driftAction, handoverAt, MUSIC_NUDGE_LIMIT } from "../roomSync";
import { LABELS, QUEUE_LABELS, formatTrackDuration } from "../roomLabels";
import { canEditQueue, canOfferWatchTogether, isMusicRoom, queueRowActions, roomWatchPath, routeForRoom } from "../roomView";
import { EMPTY_VIEW, reduceEvent, withQueue, withSnapshot, type QueueItem, type RoomSnapshot, type RoomStateData } from "../rooms";

type VState = { playing: boolean; anchor_pos_ms: number; anchor_server_ms: number; duration_ms: number; rev?: number; hold_reason?: string | null };
const V = JSON.parse(readFileSync(join(__dirname, "..", "..", "..", "..", "docs", "room-sync-vectors.json"), "utf8")) as {
  handover_at: { name: string; has_next: boolean; state: VState; expect: number | null }[];
  handover_apply: {
    name: string;
    has_next: boolean;
    next_duration_ms: number;
    now: number;
    state: VState;
    expect: { applies: boolean; rev: number; playing: boolean; anchor_pos_ms: number; anchor_server_ms: number; duration_ms: number };
  }[];
};
const hs = (s: VState) => ({
  playing: s.playing,
  anchor_pos_ms: s.anchor_pos_ms,
  anchor_server_ms: s.anchor_server_ms,
  durationMs: s.duration_ms,
  held: s.hold_reason != null,
});

function badHandoverAt(fn: typeof handoverAt): string[] {
  return V.handover_at.flatMap((v) => {
    const got = fn(hs(v.state), v.has_next);
    return got === v.expect ? [] : [`${v.name}: got ${got}, want ${v.expect}`];
  });
}

describe("shared vectors", () => {
  it("handoverAt matches every row", () => {
    expect(badHandoverAt(handoverAt)).toEqual([]);
    expect(V.handover_at.length).toBeGreaterThanOrEqual(9);
  });

  it("applyHandover starts the next item exactly at the boundary, never at now", () => {
    const bad: string[] = [];
    for (const v of V.handover_apply) {
      const s = { ...hs(v.state), rev: v.state.rev ?? 0 };
      const out = applyHandover(s, v.has_next, v.next_duration_ms, v.now);
      const got = out
        ? { applies: true, rev: out.rev, playing: out.playing, anchor_pos_ms: out.anchor_pos_ms, anchor_server_ms: out.anchor_server_ms, duration_ms: out.durationMs }
        : { applies: false, rev: s.rev, playing: s.playing, anchor_pos_ms: s.anchor_pos_ms, anchor_server_ms: s.anchor_server_ms, duration_ms: s.durationMs };
      if (JSON.stringify(got) !== JSON.stringify(v.expect)) bad.push(`${v.name}: got ${JSON.stringify(got)}`);
    }
    expect(bad).toEqual([]);
  });

  it("a handoverAt that ignores a pause or a hold fails them", () => {
    const mutant: typeof handoverAt = (s, hasNext) =>
      !hasNext || s.durationMs <= 0 ? null : s.anchor_server_ms + Math.max(0, s.durationMs - s.anchor_pos_ms);
    const bad = badHandoverAt(mutant);
    expect(bad.some((b) => b.includes("paused"))).toBe(true);
    expect(bad.some((b) => b.includes("hold"))).toBe(true);
  });

  it("the music rate nudge stays inside 2 %", () => {
    const ctx = { nudging: false, inGrace: false };
    expect(driftAction(1900, { ...ctx, nudgeLimit: MUSIC_NUDGE_LIMIT })).toEqual({ kind: "rate", rate: 0.98 });
    expect(driftAction(1900, ctx)).toEqual({ kind: "rate", rate: 0.95 });
  });
});

// ---- the queue in the reducer and the view rules -------------------------------------------------------
const item = (id: string, file: string | null, over: Partial<QueueItem> = {}): QueueItem => ({
  id, media_file_id: file, title: `T ${id}`, duration_ms: 200_000, added_by: "u1", current: false, ...over,
});
function musicSnap(queue: QueueItem[] = [item("i1", "fA", { current: true }), item("i2", "fB")], hasControl = true, kind = "track"): RoomSnapshot {
  return {
    room: { id: "r1", host_user_id: "u1", media_file_id: "fA", media_kind: kind, title: "Band - A", state: "open", everyone_controls: false, max_members: 6 },
    state: { room_id: "r1", rev: 3, playing: true, anchor_pos_ms: 0, anchor_server_ms: 1000, media_file_id: "fA", hold: null, cmd: "play", by_user_id: null, server_ms: 0, next_media_file_id: "fB", handover_at_ms: 201_000 },
    members: [],
    me: { user_id: "u1", is_host: hasControl, has_control: hasControl },
    queue,
    queue_rev: 1,
  } as RoomSnapshot;
}

describe("queue state", () => {
  it("a newer room.queue replaces the list and the state's next/handover; an older one is ignored", () => {
    const v = withSnapshot(EMPTY_VIEW, musicSnap());
    const q2 = { room_id: "r1", queue_rev: 2, queue: [item("i1", "fA", { current: true }), item("i3", "fC")], next_media_file_id: "fC", handover_at_ms: 201_000 };
    const out = reduceEvent(v, { type: "room.queue", data: q2 });
    expect(out.view.snapshot?.queue?.map((i) => i.id)).toEqual(["i1", "i3"]);
    expect(out.view.snapshot?.state.next_media_file_id).toBe("fC");
    expect(reduceEvent(out.view, { type: "room.queue", data: { ...q2, queue: [] } }).view).toBe(out.view);
    expect(reduceEvent(out.view, { type: "room.queue", data: { ...q2, room_id: "other", queue_rev: 9 } }).view).toBe(out.view);
  });

  it("queue titles are cleaned text", () => {
    const evil = "<img src=x onerror=alert(1)>\u202e\u200b";
    const v = withQueue(withSnapshot(EMPTY_VIEW, musicSnap()), {
      queue_rev: 5, queue: [item("i1", "fA", { current: true, title: evil })], next_media_file_id: null, handover_at_ms: null,
    });
    const t = v.snapshot?.queue?.[0].title ?? "";
    expect(t).toBe("<img src=x onerror=alert(1)>");
  });

  it("view rules: who edits, what each row offers, no watch route for a track room", () => {
    const s = musicSnap();
    expect(isMusicRoom(s)).toBe(true);
    expect(canEditQueue(s)).toBe(true);
    expect(canEditQueue(musicSnap(undefined, false))).toBe(false);
    expect(canEditQueue(musicSnap(undefined, true, "movie"))).toBe(false);
    expect(routeForRoom(s, undefined)).toBeNull();
    expect(roomWatchPath(s)).toBeNull();
    expect(roomWatchPath(musicSnap(undefined, true, "movie"))).toBe("/watch/fA");
    expect(canOfferWatchTogether(true, "track")).toBe(true);
    expect(canOfferWatchTogether(true, "podcast_episode")).toBe(false);
    const q = [item("i1", "fA", { current: true }), item("i2", "fB"), item("i3", "fC")];
    expect(queueRowActions(q, 0, true)).toEqual({ canRemove: true, canMoveUp: false, canMoveDown: false });
    expect(queueRowActions(q, 1, true)).toEqual({ canRemove: true, canMoveUp: false, canMoveDown: true });
    expect(queueRowActions(q, 2, true)).toEqual({ canRemove: true, canMoveUp: true, canMoveDown: false });
    expect(queueRowActions(q, 1, false)).toEqual({ canRemove: false, canMoveUp: false, canMoveDown: false });
    expect(queueRowActions([q[0]], 0, true)).toEqual({ canRemove: false, canMoveUp: false, canMoveDown: false });
    expect(LABELS.listenTogether).toBe("Listen together");
    expect(QUEUE_LABELS.queue).toBe("Queue");
    expect(formatTrackDuration(59_400)).toBe("0:59");
  });

  it("nextAfter follows queue order, not the stale current flag, and skips rows with no file", () => {
    const q = [item("i1", "fA", { current: true }), item("i2", null), item("i3", "fC")];
    expect(nextAfter(q, "fA")?.media_file_id).toBe("fC");
    expect(nextAfter(q, "fC")).toBeNull();
    expect(nextAfter(q, "zzz")).toBeNull();
  });
});

// ---- the engine on a fake native player and a manual clock ----------------------------------------------------
class Clock {
  t = 5_000_000;
  private n = 0;
  private timers: { id: number; at: number; fn: () => void; every?: number }[] = [];
  setTimeout = (fn: () => void, ms: number) => (this.timers.push({ id: ++this.n, at: this.t + ms, fn }), this.n);
  setInterval = (fn: () => void, ms: number) => (this.timers.push({ id: ++this.n, at: this.t + ms, fn, every: ms }), this.n);
  clear = (id: unknown) => void (this.timers = this.timers.filter((x) => x.id !== id));
  async advance(ms: number, after?: () => Promise<void>): Promise<void> {
    const end = this.t + ms;
    while (this.t < end) {
      this.t = Math.min(end, this.t + 50);
      for (;;) {
        const due = this.timers.filter((x) => x.at <= this.t).sort((a, b) => a.at - b.at)[0];
        if (!due) break;
        if (due.every) due.at += due.every;
        else this.timers = this.timers.filter((x) => x !== due);
        due.fn();
      }
      if (after) await after();
      await new Promise((r) => setImmediate(r));
    }
  }
}

const DUR: Record<string, number> = { A: 200_000, B: 180_000, C: 150_000 };

/** react-native-track-player's relevant behaviour: a queue, a position that runs while playing, and a
 * gapless move to the next queued item when the active one ends. */
class FakePlayer implements RoomMusicPlayer {
  queue: RoomTrack[] = [];
  active = 0;
  playing = false;
  base = 0;
  since = 0;
  rate = 1;
  playCalls: { id: string | null; at: number }[] = [];
  appended: string[] = [];
  constructor(private clock: Clock) {}
  private pos(): number {
    return this.playing ? this.base + ((this.clock.t - this.since) / 1000) * this.rate : this.base;
  }
  /** The native player's own queue advance, called by the clock. */
  step(): void {
    const cur = this.queue[this.active];
    if (!cur || !this.playing) return;
    const dur = (cur.durationSec ?? 0);
    if (this.pos() >= dur && this.queue[this.active + 1]) {
      this.active += 1;
      this.base = 0;
      this.since = this.clock.t;
    }
  }
  async setQueue(tracks: RoomTrack[]) { this.queue = [...tracks]; this.active = 0; this.playing = false; this.base = 0; }
  async appendTrack(t: RoomTrack) { this.queue.push(t); this.appended.push(t.id); }
  async removeAfterFirst() { this.queue = this.queue.filter((_, i) => i <= this.active).slice(0); this.queue.splice(this.active + 1); }
  async removeFirst() { this.queue.shift(); this.active = Math.max(0, this.active - 1); }
  async play() { if (!this.playing) { this.playing = true; this.since = this.clock.t; this.playCalls.push({ id: this.queue[this.active]?.id ?? null, at: this.clock.t }); } }
  async pause() { if (this.playing) { this.base = this.pos(); this.playing = false; } }
  async seekTo(sec: number) { this.base = sec; this.since = this.clock.t; }
  async setRate(r: number) { this.base = this.pos(); this.since = this.clock.t; this.rate = r; }
  async queueIds() { return this.queue.map((t) => t.id); }
  async activeId() { return this.queue[this.active]?.id ?? null; }
  async position() { return this.pos(); }
  async state(): Promise<"playing" | "paused" | "buffering" | "idle"> { return this.playing ? "playing" : "paused"; }
}

function stateAt(over: Partial<RoomStateData> = {}): RoomStateData {
  return { room_id: "r1", rev: 1, playing: true, anchor_pos_ms: 0, anchor_server_ms: 0, media_file_id: "A", hold: null, cmd: "play", by_user_id: null, server_ms: 0, next_media_file_id: "B", handover_at_ms: 0, ...over } as RoomStateData;
}
const q = (...ids: string[]): QueueItem[] => ids.map((id, i) => item(`q${id}`, id, { current: i === 0, duration_ms: DUR[id] }));

function rig(opts: { hasPlayer?: boolean; mutantNoTopUp?: boolean } = {}) {
  const clock = new Clock();
  const player = new FakePlayer(clock);
  const reports: { state: string; has_player: boolean }[] = [];
  const resolved: string[] = [];
  const deps: RoomMusicDeps = {
    player,
    resolveTrack: async (id) => {
      resolved.push(id);
      return { id, url: `/s/${id}`, title: id, durationSec: DUR[id] / 1000 };
    },
    hasPlayer: opts.hasPlayer ?? true,
    serverNow: () => clock.t,
    now: () => clock.t,
    report: (r) => reports.push({ state: r.state, has_player: r.has_player }),
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clear,
    setInterval: clock.setInterval,
    clearInterval: clock.clear,
  };
  if (opts.mutantNoTopUp) player.appendTrack = async () => undefined;       // the native queue never gets the next item
  const engine = new RoomMusicEngine(deps);
  const T0 = clock.t;
  const start = T0 + 1200;
  const at = start + DUR.A;
  return { clock, player, reports, resolved, engine, start, at };
}

async function runThrough(r: ReturnType<typeof rig>, extra = 1500) {
  const st = stateAt({ anchor_server_ms: r.start, handover_at_ms: r.at });
  r.engine.start(st, q("A", "B"));
  await r.engine.idle();
  await r.clock.advance(r.at - r.clock.t + extra, async () => {
    r.player.step();
    await r.engine.idle();
  });
}

describe("room music engine", () => {
  it("keeps the native queue at [current, next] so the track change is the player's own gapless one", async () => {
    const r = rig();
    r.engine.start(stateAt({ anchor_server_ms: r.start, handover_at_ms: r.at }), q("A", "B"));
    await r.engine.idle();
    await r.clock.advance(500, async () => void (await r.engine.idle()));
    expect(await r.player.queueIds()).toEqual(["A", "B"]);
  });

  it("at the boundary the native player moves to the next track on its own and the engine follows it", async () => {
    const r = rig();
    await runThrough(r);
    expect(await r.player.activeId()).toBe("B");
    expect(r.player.queue.map((t) => t.id)).toEqual(["B"]);           // the finished item is dropped, nothing else is queued
    expect(r.player.playing).toBe(true);
    expect(Math.abs((await r.player.position()) - 1.5)).toBeLessThan(0.4);
    expect(r.player.playCalls.length).toBe(1);                            // one start at the beginning; the handover needed no JS play
  });

  it("the server's load for the track already playing only re-anchors it (no restart)", async () => {
    const r = rig();
    await runThrough(r);
    const calls = r.player.playCalls.length;
    r.engine.update(stateAt({ rev: 2, cmd: "load", media_file_id: "B", anchor_server_ms: r.at, next_media_file_id: null, handover_at_ms: null }), q("B"));
    await r.engine.idle();
    await r.clock.advance(1000, async () => void (await r.engine.idle()));
    expect(r.player.playCalls.length).toBe(calls);
    expect(await r.player.activeId()).toBe("B");
  });

  it("only the join is a catch-up, and reporting stays out of catching_up after the handover", async () => {
    const r = rig();
    await runThrough(r);
    expect(r.reports[0].state).toBe("catching_up");
    const idx = r.reports.findIndex((x, i) => i > 0 && x.state === "ready");
    expect(idx).toBeGreaterThan(0);
    expect(r.reports.slice(idx).every((x) => x.state !== "catching_up")).toBe(true);
  });

  it("an edit of the next item replaces the native queue's second slot", async () => {
    const r = rig();
    r.engine.start(stateAt({ anchor_server_ms: r.start, handover_at_ms: r.at }), q("A", "B"));
    await r.engine.idle();
    r.engine.update(stateAt({ rev: 1, anchor_server_ms: r.start, handover_at_ms: r.at, next_media_file_id: "C" }), q("A", "C"));
    await r.engine.idle();
    expect(await r.player.queueIds()).toEqual(["A", "C"]);
  });

  it("a server-driven change of track (next) replaces the native queue", async () => {
    const r = rig();
    r.engine.start(stateAt({ anchor_server_ms: r.start, handover_at_ms: r.at }), q("A", "B"));
    await r.engine.idle();
    r.engine.update(stateAt({ rev: 2, cmd: "load", media_file_id: "B", anchor_server_ms: r.clock.t + 1200, next_media_file_id: "C", handover_at_ms: r.clock.t + 1200 + DUR.B }), q("B", "C"));
    await r.engine.idle();
    expect(await r.player.queueIds()).toEqual(["B", "C"]);
  });

  it("a TV member has no player: it reports has_player false and never touches the player", async () => {
    const r = rig({ hasPlayer: false });
    r.engine.start(stateAt({ anchor_server_ms: r.start, handover_at_ms: r.at }), q("A", "B"));
    r.engine.update(stateAt({ rev: 2 }), q("A", "B"));
    await r.engine.idle();
    await r.clock.advance(3000);
    expect(r.reports).toEqual([{ state: "ready", has_player: false }]);
    expect(r.player.queue).toEqual([]);
    expect(r.player.playCalls).toEqual([]);
    expect(r.resolved).toEqual([]);
  });

  it("stop pauses and leaves the wait-set", async () => {
    const r = rig();
    await runThrough(r, 0);
    r.engine.stop();
    await r.engine.idle();
    expect(r.player.playing).toBe(false);
    expect(r.reports[r.reports.length - 1]).toEqual({ state: "ready", has_player: false });
  });

  /** JS is frozen in the background (no timer fires, the clock still moves) and the native player is
   * 6 s behind the room when the app comes back. Returns the position error right after the foreground. */
  async function foregroundError(mutantNoForeground: boolean): Promise<number> {
    const r = rig();
    r.engine.start(stateAt({ anchor_server_ms: r.start, handover_at_ms: r.at }), q("A", "B"));
    await r.engine.idle();
    await r.clock.advance(20_000, async () => {
      r.player.step();
      await r.engine.idle();
    });
    r.clock.t += 30_000;                       // background: time passes, no timer runs
    r.player.base -= 6;                        // the native player lagged while the process was throttled
    if (!mutantNoForeground) r.engine.appState("active");
    await r.engine.idle();
    return Math.abs((await r.player.position()) - (r.clock.t - r.start) / 1000);
  }

  it("coming back to the foreground re-applies the room's state at once (the drifted player is brought back)", async () => {
    expect(await foregroundError(false)).toBeLessThan(1);
  });

  it("mutant: with no foreground handling the player is still 6 s off right after the foreground", async () => {
    expect(await foregroundError(true)).toBeGreaterThan(5);
  });

  it("mutant: an engine that never tops up the native queue fails the handover scenario", async () => {
    const r = rig({ mutantNoTopUp: true });
    await runThrough(r);
    expect(await r.player.activeId()).not.toBe("B");
  });
});

// ---- hidden items (Checker B1, Jon 12-26): no stream request, silent, back on the room clock -------------------
const HID_MS = 123_000;
const hiddenRow = (id: string, over: Partial<QueueItem> = {}): QueueItem =>
  item(id, null, { title: "Hidden song", duration_ms: 0, hidden: true, ...over });

describe("hidden items", () => {
  it("nextAfter stops at a hidden row: the native queue must not run on to the visible item behind it", () => {
    const rows = [item("i1", "fA", { current: true }), hiddenRow("i2"), item("i3", "fC")];
    expect(nextAfter(rows, "fA")).toBeNull();
    expect(nextAfter([item("i1", "fA", { current: true }), item("i2", null), item("i3", "fC")], "fA")?.media_file_id).toBe("fC");
  });

  /** A plays and the next item is hidden from this member (the state names none). At A's boundary the
   * server's `load` for the hidden item arrives with no file id; later `load` for C names it. */
  async function hiddenScenario(mutate?: (e: RoomMusicEngine) => void) {
    const r = rig();
    if (mutate) mutate(r.engine);
    const queueA = [item("qA", "A", { current: true, duration_ms: DUR.A }), hiddenRow("qH"), item("qC", "C", { duration_ms: DUR.C })];
    r.engine.start(stateAt({ anchor_server_ms: r.start, next_media_file_id: null, handover_at_ms: null }), queueA);
    await r.engine.idle();
    const nativeBefore = await r.player.queueIds();
    await r.clock.advance(r.at - r.clock.t + 300, async () => {
      r.player.step();
      await r.engine.idle();
    });
    const at2 = r.at + HID_MS;
    const queueH = [{ ...hiddenRow("qH"), current: true }, item("qC", "C", { duration_ms: DUR.C })];
    r.engine.update(stateAt({ rev: 2, cmd: "load", media_file_id: null, anchor_server_ms: r.at, next_media_file_id: "C", handover_at_ms: at2 }), queueH);
    await r.engine.idle();
    const during = { playing: r.player.playing, resolved: [...r.resolved], reports: r.reports.slice() };
    await r.clock.advance(at2 - r.clock.t, async () => {
      r.player.step();
      await r.engine.idle();
    });
    const duringAfter = { playing: r.player.playing, resolved: [...r.resolved] };
    r.engine.update(stateAt({ rev: 3, cmd: "load", media_file_id: "C", anchor_server_ms: at2, next_media_file_id: null, handover_at_ms: null }), [item("qC", "C", { current: true, duration_ms: DUR.C })]);
    await r.engine.idle();
    await r.clock.advance(1500, async () => {
      r.player.step();
      await r.engine.idle();
    });
    return { ...r, at2, nativeBefore, during, duringAfter, queueH };
  }

  it("the native queue holds nothing after A, nothing is requested for the hidden item, and the member goes silent", async () => {
    const g = await hiddenScenario();
    expect(g.nativeBefore).toEqual(["A"]);
    expect(g.during.playing).toBe(false);
    expect(g.during.resolved).toEqual(["A"]);
    expect(g.during.reports[g.during.reports.length - 1]).toEqual({ state: "ready", has_player: false });
    expect(g.duringAfter).toEqual({ playing: false, resolved: ["A"] });         // still nothing for the whole hidden item
  });

  it("the next visible item starts on the room clock, as a catch-up that never holds the room", async () => {
    const g = await hiddenScenario();
    expect(g.resolved).toEqual(["A", "C"]);
    expect(await g.player.activeId()).toBe("C");
    expect(g.player.playing).toBe(true);
    expect(Math.abs((await g.player.position()) - (g.clock.t - g.at2) / 1000)).toBeLessThan(1.5);
    const after = g.reports.slice(g.reports.findIndex((x) => !x.has_player) + 1);
    expect(after[0]).toEqual({ state: "catching_up", has_player: true });
    expect(after.every((x) => x.state !== "buffering")).toBe(true);
  });

  it("a member that starts on a hidden item (a reconnect snapshot) plays nothing and asks for nothing", async () => {
    const r = rig();
    r.engine.start(stateAt({ media_file_id: null, anchor_server_ms: r.start, next_media_file_id: null, handover_at_ms: null }), [hiddenRow("qH", { current: true })]);
    await r.engine.idle();
    await r.clock.advance(5000, async () => void (await r.engine.idle()));
    expect(r.resolved).toEqual([]);
    expect(r.player.playCalls).toEqual([]);
    expect(r.reports).toEqual([{ state: "ready", has_player: false }]);
  });

  it("mutant: an engine that ignores a state with no file keeps playing and never leaves the wait-set", async () => {
    const g = await hiddenScenario((e) => {
      (e as unknown as { skipHidden: () => Promise<void> }).skipHidden = async () => undefined;
    });
    expect(g.during.playing).toBe(true);
    expect(g.during.reports.some((x) => x.has_player === false)).toBe(false);
  });
});
