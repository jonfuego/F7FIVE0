// node:test: music rooms on the web (Range E). The handover rows of the shared vectors, the queue
// in the reducer and the client, the view rules for the queue panel, and the audio engine driven
// by two fake audio elements and a manual clock (the preload / gapless boundary is MEASURED, and
// a mutant without the preload must fail the same measurement).
//
// Run: node --import ./scripts/register-ts-loader.mjs --test lib/room-music.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { applyHandover, driftAction, handoverAt, MUSIC_NUDGE_LIMIT, PRELOAD_LEAD_MS } from "./room-sync.ts";
import { PROMOTE_LEAD_MS, RETIRE_MS, RoomAudioEngine, type AudioLike, type StreamInfo } from "./room-audio.ts";
import {
  createRoomsApi,
  EMPTY_VIEW,
  reduceEvent,
  withQueue,
  withSnapshot,
  type Http,
  type QueueItem,
  type RoomSnapshot,
  type RoomStateData,
} from "./rooms.ts";
import { canEditQueue, isMusicRoom, queueRowActions, roomWatchHref, routeForRoom } from "./room-view.ts";
import { errorLabel } from "./room-store.ts";
import { ApiError } from "./client-api.ts";

type VState = {
  playing: boolean;
  anchor_pos_ms: number;
  anchor_server_ms: number;
  duration_ms: number;
  rev?: number;
  hold_reason?: string | null;
};
const VECTORS = JSON.parse(readFileSync(new URL("../../docs/room-sync-vectors.json", import.meta.url), "utf8")) as {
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

// ---- the shared vectors ---------------------------------------------------------------------
function badHandoverAt(fn: typeof handoverAt): string[] {
  return VECTORS.handover_at.flatMap((v) => {
    const got = fn(hs(v.state), v.has_next);
    return got === v.expect ? [] : [`${v.name}: got ${got}, want ${v.expect}`];
  });
}

test("vectors: handoverAt matches every row", () => {
  assert.deepEqual(badHandoverAt(handoverAt), []);
  assert.ok(VECTORS.handover_at.length >= 9);
});

test("vectors: applyHandover starts the next item exactly at the boundary, never at now", () => {
  const bad: string[] = [];
  for (const v of VECTORS.handover_apply) {
    const s = { ...hs(v.state), rev: v.state.rev ?? 0 };
    const out = applyHandover(s, v.has_next, v.next_duration_ms, v.now);
    const got = out
      ? { applies: true, rev: out.rev, playing: out.playing, anchor_pos_ms: out.anchor_pos_ms, anchor_server_ms: out.anchor_server_ms, duration_ms: out.durationMs }
      : { applies: false, rev: s.rev, playing: s.playing, anchor_pos_ms: s.anchor_pos_ms, anchor_server_ms: s.anchor_server_ms, duration_ms: s.durationMs };
    if (JSON.stringify(got) !== JSON.stringify(v.expect)) bad.push(`${v.name}: got ${JSON.stringify(got)}`);
  }
  assert.deepEqual(bad, []);
});

test("vectors: a handoverAt that ignores a pause or a hold fails them", () => {
  const mutant: typeof handoverAt = (s, hasNext) =>
    !hasNext || s.durationMs <= 0 ? null : s.anchor_server_ms + Math.max(0, s.durationMs - s.anchor_pos_ms);
  const bad = badHandoverAt(mutant);
  assert.ok(bad.some((b) => b.includes("paused")) && bad.some((b) => b.includes("hold")));
});

test("the music rate nudge stays inside +/-2 %, the video one inside +/-5 %", () => {
  const ctx = { nudging: false, inGrace: false };
  const slow = driftAction(1900, { ...ctx, nudgeLimit: MUSIC_NUDGE_LIMIT });
  const fast = driftAction(-1900, { ...ctx, nudgeLimit: MUSIC_NUDGE_LIMIT });
  assert.deepEqual([slow, fast], [{ kind: "rate", rate: 0.98 }, { kind: "rate", rate: 1.02 }]);
  assert.deepEqual(driftAction(1900, ctx), { kind: "rate", rate: 0.95 });
  assert.deepEqual(driftAction(100, { ...ctx, nudgeLimit: MUSIC_NUDGE_LIMIT }), { kind: "none" });
});

// ---- the queue in the reducer and the client ---------------------------------------------------------
const item = (id: string, file: string | null, over: Partial<QueueItem> = {}): QueueItem => ({
  id, media_file_id: file, title: `T ${id}`, duration_ms: 200_000, added_by: "u1", current: false, ...over,
});
function musicSnap(queue: QueueItem[] = [item("i1", "fA", { current: true }), item("i2", "fB")], rev = 1): RoomSnapshot {
  return {
    room: { id: "r1", host_user_id: "u1", media_file_id: "fA", media_kind: "track", title: "Band - A", state: "open", everyone_controls: false, max_members: 6 },
    state: { room_id: "r1", rev: 3, playing: true, anchor_pos_ms: 0, anchor_server_ms: 1000, media_file_id: "fA", hold: null, cmd: "play", by_user_id: null, server_ms: 0, next_media_file_id: "fB", handover_at_ms: 201_000 },
    members: [],
    me: { user_id: "u1", is_host: true, has_control: true },
    queue, queue_rev: rev,
  };
}

test("reducer: a newer room.queue replaces the list and the state's next/handover; an older one is ignored", () => {
  let v = withSnapshot(EMPTY_VIEW, musicSnap());
  const q2 = { room_id: "r1", queue_rev: 2, queue: [item("i1", "fA", { current: true }), item("i3", "fC")], next_media_file_id: "fC", handover_at_ms: 201_000 };
  const out = reduceEvent(v, { type: "room.queue", data: q2 });
  assert.equal(out.effect, "none");
  assert.deepEqual(out.view.snapshot?.queue?.map((i) => i.id), ["i1", "i3"]);
  assert.equal(out.view.snapshot?.state.next_media_file_id, "fC");
  assert.equal(out.view.snapshot?.queue_rev, 2);
  v = out.view;
  const stale = reduceEvent(v, { type: "room.queue", data: { ...q2, queue_rev: 2, queue: [] } });
  assert.equal(stale.view, v);
  assert.equal(reduceEvent(v, { type: "room.queue", data: { ...q2, room_id: "other", queue_rev: 9 } }).view, v);
});

test("reducer and client: queue titles are cleaned text", () => {
  const evil = "<img src=x onerror=alert(1)>\u202e\u200b";
  const v = withQueue(withSnapshot(EMPTY_VIEW, musicSnap()), {
    queue_rev: 5, queue: [item("i1", "fA", { current: true, title: evil })], next_media_file_id: null, handover_at_ms: null,
  });
  const t = v.snapshot?.queue?.[0].title ?? "";
  assert.equal(t, "<img src=x onerror=alert(1)>");
  assert.ok(!t.includes("\u202e") && !t.includes("\u200b"));
});

function kit(reply: unknown) {
  const calls: { method: string; path: string; body?: unknown }[] = [];
  const http: Http = {
    get: async <T,>(path: string) => (calls.push({ method: "GET", path }), reply as T),
    post: async <T,>(path: string, body?: unknown) => (calls.push({ method: "POST", path, body }), reply as T),
    patch: async <T,>(path: string, body?: unknown) => (calls.push({ method: "PATCH", path, body }), reply as T),
    del: async <T,>(path: string) => (calls.push({ method: "DELETE", path }), reply as T),
  };
  return { api: createRoomsApi(http), calls };
}

test("client: queue add, move and remove hit the typed routes", async () => {
  const k = kit({ queue_rev: 2, queue: [], next_media_file_id: null, handover_at_ms: null });
  await k.api.queueAdd("r1", ["a", "b"]);
  await k.api.queueMove("r1", "i/2", 3.9);
  await k.api.queueRemove("r1", "i2");
  assert.deepEqual(k.calls, [
    { method: "POST", path: "/api/rooms/r1/queue", body: { media_file_ids: ["a", "b"] } },
    { method: "PATCH", path: "/api/rooms/r1/queue/i%2F2", body: { to_index: 3 } },
    { method: "DELETE", path: "/api/rooms/r1/queue/i2" },
  ]);
  assert.equal(errorLabel(new ApiError(409, "queue_full")), "Queue is full");
});

test("view rules: who edits the queue, what each row offers, where a music room does not navigate", () => {
  const s = musicSnap();
  assert.equal(isMusicRoom(s), true);
  assert.equal(canEditQueue(s), true);
  assert.equal(canEditQueue({ ...s, me: { ...s.me, has_control: false } }), false);
  assert.equal(canEditQueue({ ...s, room: { ...s.room, media_kind: "movie" } }), false);
  assert.equal(routeForRoom(s, undefined), null);                                  // no /watch page for a track room
  assert.equal(roomWatchHref(s), null);
  assert.equal(roomWatchHref({ ...s, room: { ...s.room, media_kind: "movie" } }), "/watch/fA?room=r1");
  const q = [item("i1", "fA", { current: true }), item("i2", "fB"), item("i3", "fC")];
  assert.deepEqual(queueRowActions(q, 0, true), { canRemove: true, canMoveUp: false, canMoveDown: false });
  assert.deepEqual(queueRowActions(q, 1, true), { canRemove: true, canMoveUp: false, canMoveDown: true });
  assert.deepEqual(queueRowActions(q, 2, true), { canRemove: true, canMoveUp: true, canMoveDown: false });
  assert.deepEqual(queueRowActions(q, 1, false), { canRemove: false, canMoveUp: false, canMoveDown: false });
  assert.deepEqual(queueRowActions([q[0]], 0, true), { canRemove: false, canMoveUp: false, canMoveDown: false });
});

// ---- the audio engine on fake elements and a manual clock ---------------------------------------------------
class Clock {
  t = 5_000_000;
  private n = 0;
  private timers: { id: number; at: number; fn: () => void; every?: number }[] = [];
  setTimeout = (fn: () => void, ms: number) => (this.timers.push({ id: ++this.n, at: this.t + ms, fn }), this.n);
  setInterval = (fn: () => void, ms: number) => (this.timers.push({ id: ++this.n, at: this.t + ms, fn, every: ms }), this.n);
  clear = (id: unknown) => void (this.timers = this.timers.filter((x) => x.id !== id));
  async advance(ms: number): Promise<void> {
    const end = this.t + ms;
    while (this.t < end) {
      this.t = Math.min(end, this.t + 10);
      for (;;) {
        const due = this.timers.filter((x) => x.at <= this.t).sort((a, b) => a.at - b.at)[0];
        if (!due) break;
        if (due.every) due.at += due.every;
        else this.timers = this.timers.filter((x) => x !== due);
        due.fn();
      }
      await new Promise((r) => setImmediate(r));
    }
  }
}

class FakeAudio implements AudioLike {
  src = "";
  paused = true;
  playbackRate = 1;
  preservesPitch = false;
  preload = "";
  loadedAt: number | null = null;
  playCalls: number[] = [];
  private base = 0;
  private since = 0;
  private clock: Clock;
  readonly name: string;
  constructor(clock: Clock, name: string) {
    this.clock = clock;
    this.name = name;
  }
  get currentTime(): number {
    return this.paused ? this.base : this.base + ((this.clock.t - this.since) / 1000) * this.playbackRate;
  }
  set currentTime(v: number) {
    this.base = v;
    this.since = this.clock.t;
  }
  play(): Promise<void> {
    if (this.loadedAt === null) return Promise.reject(new Error("no source"));
    if (this.paused) {
      this.paused = false;
      this.since = this.clock.t;
      this.playCalls.push(this.clock.t);
    }
    return Promise.resolve();
  }
  pause(): void {
    if (!this.paused) {
      this.base = this.currentTime;
      this.paused = true;
    }
  }
  addEventListener(): void {}
  removeEventListener(): void {}
  /** When the listener would first HEAR it: it has to be loaded and asked to play. */
  audibleAt(): number | null {
    const first = this.playCalls[0];
    return first === undefined || this.loadedAt === null ? null : Math.max(first, this.loadedAt);
  }
}

const DUR = 200_000;
function stateAt(over: Partial<RoomStateData> = {}): RoomStateData {
  return { room_id: "r1", rev: 1, playing: true, anchor_pos_ms: 0, anchor_server_ms: 0, media_file_id: "A", hold: null, cmd: "play", by_user_id: null, server_ms: 0, next_media_file_id: "B", handover_at_ms: 0, ...over };
}

function rig(opts: { preloadLeadMs?: number; resolveMs?: number } = {}) {
  const clock = new Clock();
  const els: FakeAudio[] = [];
  const requested: { id: string; at: number }[] = [];
  const reports: { state: string; at: number; hasPlayer: boolean }[] = [];
  const engine = new RoomAudioEngine({
    createAudio: () => {
      const e = new FakeAudio(clock, `el${els.length}`);
      els.push(e);
      return e;
    },
    resolveStream: (id) =>
      new Promise<StreamInfo>((res) => {
        requested.push({ id, at: clock.t });
        clock.setTimeout(() => res({ url: `/s/${id}`, mode: "direct" }), opts.resolveMs ?? 400);
      }),
    attach: (el, s) => {
      const f = el as FakeAudio;
      f.src = s.url;
      f.loadedAt = clock.t;
    },
    detach: (el) => {
      const f = el as FakeAudio;
      f.src = "";
      f.loadedAt = null;
    },
    serverNow: () => clock.t,
    now: () => clock.t,
    report: (r) => reports.push({ state: r.state, at: clock.t, hasPlayer: r.has_player }),
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clear,
    setInterval: clock.setInterval,
    clearInterval: clock.clear,
    preloadLeadMs: opts.preloadLeadMs,
  });
  const T0 = clock.t;
  const start = T0 + 1200;                       // the room's play, LEAD later
  const at = start + DUR;                        // track A ends: the handover
  const q = (...ids: string[]): QueueItem[] =>
    ids.map((id, i) => item(`q${id}`, id, { current: i === 0, duration_ms: id === "A" ? DUR : 180_000 }));
  return { clock, els, requested, reports, engine, T0, start, at, q };
}

async function gapScenario(opts: { preloadLeadMs?: number }) {
  const r = rig(opts);
  const st = stateAt({ anchor_server_ms: r.start, handover_at_ms: r.at, next_media_file_id: "B" });
  r.engine.start(st, r.q("A", "B"));
  await r.clock.advance(r.at - r.clock.t - 11_000);
  const before = r.requested.map((x) => x.id);
  await r.clock.advance(11_000 + 1500);          // through the boundary
  return { ...r, before, gapMs: (r.els[1].audibleAt() ?? Infinity) - r.at };
}

test("engine: the next track is requested only inside the preload window, into the idle element", async () => {
  const g = await gapScenario({});
  assert.deepEqual(g.before, ["A"], "B must not be requested more than 10 s ahead");
  const b = g.requested.find((x) => x.id === "B");
  assert.ok(b && b.at >= g.at - PRELOAD_LEAD_MS - 300 && b.at <= g.at - PRELOAD_LEAD_MS + 300, `B requested at ${b && b.at - g.at}`);
  assert.equal(g.els[0].preservesPitch && g.els[1].preservesPitch, true);
  assert.equal(g.els[1].src, "/s/B");
  assert.deepEqual(g.requested.map((x) => x.id), ["A", "B"], "after the handover B is not requested again into the old element");
});

test("engine: the boundary adds at most 100 ms of silence (two elements, the second preloaded)", async () => {
  const g = await gapScenario({});
  assert.ok(g.gapMs >= 0 && g.gapMs <= 100, `gap ${g.gapMs} ms`);
  assert.equal(g.els[0].paused, true, "the old element is paused after the boundary");
  assert.equal(g.els[1].paused, false);
  assert.ok(Math.abs(g.els[1].currentTime - 1.5) < 0.3, `B at ${g.els[1].currentTime}s`);
});

test("engine: the server's load event for the track already playing only re-anchors it", async () => {
  const g = await gapScenario({});
  const plays = g.els[1].playCalls.length;
  const pos = g.els[1].currentTime;
  g.engine.update(stateAt({ rev: 2, cmd: "load", media_file_id: "B", anchor_server_ms: g.at, next_media_file_id: null, handover_at_ms: null }), g.q("B"));
  await g.clock.advance(1100);
  assert.equal(g.els[1].playCalls.length, plays, "no second start");
  assert.ok(g.els[1].currentTime > pos && g.els[1].currentTime - pos < 1.5, "no seek back to 0");
  assert.equal(g.els[0].paused, true);
});

test("engine: only the join is a catch-up; reporting stays `ready` through the handover", async () => {
  const g = await gapScenario({});
  const first = g.reports[0].state;
  const after = g.reports.filter((x) => x.at > g.at - 200).map((x) => x.state);
  assert.equal(first, "catching_up");
  assert.ok(after.length > 0 && after.every((s) => s !== "catching_up"), `after the boundary: ${after.join(",")}`);
});

test("engine: a pause before the boundary cancels the swap, and a later play schedules a new one", async () => {
  const r = rig();
  r.engine.start(stateAt({ anchor_server_ms: r.start, handover_at_ms: r.at }), r.q("A", "B"));
  await r.clock.advance(r.at - r.clock.t - 20_000);
  const pos = r.els[0].currentTime * 1000;
  r.engine.update(stateAt({ rev: 2, cmd: "pause", playing: false, anchor_pos_ms: pos, anchor_server_ms: r.clock.t, handover_at_ms: null }), r.q("A", "B"));
  await r.clock.advance(30_000);                 // the old boundary passes
  assert.equal(r.els[1].playCalls.length, 0, "B never started");
  assert.equal(r.els[0].paused, true);
  const t = r.clock.t;
  const at2 = t + 1200 + (DUR - pos);
  r.engine.update(stateAt({ rev: 3, cmd: "play", anchor_pos_ms: pos, anchor_server_ms: t + 1200, handover_at_ms: at2 }), r.q("A", "B"));
  await r.clock.advance(at2 - r.clock.t + 1000);
  assert.ok((r.els[1].audibleAt() ?? Infinity) - at2 <= 100, "rescheduled handover is gapless too");
  assert.equal(r.els[1].paused, false);
});

test("engine: editing the next item reloads the idle element with the new one", async () => {
  const r = rig();
  r.engine.start(stateAt({ anchor_server_ms: r.start, handover_at_ms: r.at }), r.q("A", "B"));
  await r.clock.advance(r.at - r.clock.t - 8_000);
  assert.equal(r.els[1].src, "/s/B");
  r.engine.update(stateAt({ rev: 1, next_media_file_id: "C", anchor_server_ms: r.start, handover_at_ms: r.at }), r.q("A", "C"));
  await r.clock.advance(1_000);
  assert.deepEqual(r.requested.map((x) => x.id), ["A", "B", "C"]);
  assert.equal(r.els[1].src, "/s/C");
  await r.clock.advance(8_000 + 500);
  assert.equal(r.els[1].src, "/s/C");
  assert.ok((r.els[1].audibleAt() ?? Infinity) - r.at <= 100);
});

test("engine: stop silences both elements and leaves the wait-set", async () => {
  const r = rig();
  r.engine.start(stateAt({ anchor_server_ms: r.start, handover_at_ms: r.at }), r.q("A", "B"));
  await r.clock.advance(3000);
  r.engine.stop();
  assert.ok(r.els.every((e) => e.paused && e.src === ""));
  assert.equal(r.reports.at(-1)?.state, "ready");
});

// Negative control: the same measurement against an engine that does not preload.
test("mutant: without the preload the boundary measurement fails (the gap is the stream's start-up)", async () => {
  const g = await gapScenario({ preloadLeadMs: 0 });
  assert.ok(g.gapMs > 100, `the mutant's gap was only ${g.gapMs} ms, so the scenario does not detect a missing preload`);
});

test("engine constants: the swap leads the boundary, the old element retires right after it", () => {
  assert.ok(PROMOTE_LEAD_MS > 0 && PROMOTE_LEAD_MS < PRELOAD_LEAD_MS && RETIRE_MS > 0);
});

// ---- hidden items (Checker B1, Jon 12-26): no stream request, silent, on the room clock ------------------
const HID_MS = 123_000;
const hiddenRow = (id: string): QueueItem => item(id, null, { title: "Hidden song", duration_ms: 0, hidden: true });

/** A plays; the next item is hidden from this member (the state names none). At A's boundary the
 * server's `load` for the hidden item arrives with no file id, and its own next item is C. */
async function hiddenScenario(mutate?: (e: RoomAudioEngine) => void) {
  const r = rig();
  if (mutate) mutate(r.engine);
  r.engine.start(stateAt({ anchor_server_ms: r.start, next_media_file_id: null, handover_at_ms: null }), [
    item("qA", "A", { current: true, duration_ms: DUR }), hiddenRow("qH"), item("qC", "C"),
  ]);
  await r.clock.advance(r.at - r.clock.t + 300);
  const at2 = r.at + HID_MS;
  r.engine.update(
    stateAt({ rev: 2, cmd: "load", media_file_id: null, anchor_server_ms: r.at, next_media_file_id: "C", handover_at_ms: at2 }),
    [{ ...hiddenRow("qH"), current: true }, item("qC", "C")],
  );
  const justAfter = r.clock.t;
  await r.clock.advance(at2 - 11_000 - r.clock.t);
  const before = r.requested.map((x) => x.id);
  await r.clock.advance(11_000 + 1500);
  const c = r.els.find((e) => e.src === "/s/C") ?? null;
  return { ...r, at2, justAfter, before, c };
}

test("engine: a hidden item asks for no stream, is silent, and the next visible item starts on the room clock", async () => {
  const g = await hiddenScenario();
  assert.deepEqual(g.before, ["A"], "nothing was requested for the hidden item or for C ahead of its window");
  assert.deepEqual(g.requested.map((x) => x.id), ["A", "C"], "no request ever named a hidden item");
  assert.equal(g.els.find((e) => e.src === "/s/A") ?? null, null, "A's element was released");
  assert.ok(g.c !== null && !g.c.paused, "C plays");
  assert.ok((g.c?.audibleAt() ?? Infinity) - g.at2 <= 100, `C started ${(g.c?.audibleAt() ?? Infinity) - g.at2} ms after the boundary`);
  assert.ok(Math.abs((g.c?.currentTime ?? 0) - 1.5) < 0.3, "and sits where the room clock says");
  const gone = g.reports.filter((x) => x.at >= g.justAfter);
  assert.equal(gone[0].hasPlayer, false, "the member leaves the wait-set the moment the item is hidden");
  assert.ok(gone.every((x) => x.state !== "buffering"), "a hidden item never reads as buffering");
});

test("engine: a hidden item is skipped even when the member starts on it (a reconnect snapshot)", async () => {
  const r = rig();
  r.engine.start(stateAt({ media_file_id: null, anchor_server_ms: r.start, next_media_file_id: null, handover_at_ms: null }), [
    { ...hiddenRow("qH"), current: true },
  ]);
  await r.clock.advance(30_000);
  assert.deepEqual(r.requested, []);
  assert.ok(r.els.every((e) => e.paused && e.playCalls.length === 0));
  assert.deepEqual(r.reports.map((x) => [x.state, x.hasPlayer]), [["ready", false]]);
});

test("engine: a stale re-delivery of the hidden state does not silence the track that just took over", async () => {
  const g = await hiddenScenario();
  const playing = g.c?.currentTime ?? 0;
  g.engine.update(
    stateAt({ rev: 2, cmd: "load", media_file_id: null, anchor_server_ms: g.at, next_media_file_id: "C", handover_at_ms: g.at2 }),
    [{ ...hiddenRow("qH"), current: true }, item("qC", "C")],
  );
  await g.clock.advance(500);
  assert.equal(g.c?.paused, false);
  assert.ok((g.c?.currentTime ?? 0) > playing);
});

test("mutant: an engine that ignores a state with no file keeps playing the old track and fails the hidden scenario", async () => {
  const g = await hiddenScenario((e) => {
    (e as unknown as { skipHidden: () => void }).skipHidden = () => {};
  });
  assert.notEqual(g.els.find((e) => e.src === "/s/A") ?? null, null, "the mutant still holds A");
  assert.ok(!g.reports.some((x) => x.at >= g.justAfter && x.hasPlayer === false), "and never leaves the wait-set");
});
