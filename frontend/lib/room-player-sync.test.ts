// node:test: the room player sync against a player model (a simulated element with
// a clock, a start-up wait, a cost per seek, an HLS encode start and a play() that
// can be refused). Built from Checker's Range B probes A to D, plus the first-clock
// wait (S3) and the controller's refused-play signal.
//
// Run: node --import ./scripts/register-ts-loader.mjs --test lib/room-player-sync.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { RoomPlayerSync, type PlayerSyncDeps } from "./room-player-sync.ts";
import { videoElementController } from "./playerController.ts";

type Opts = {
  startPos?: number;
  /** Where the element's clock 0 sits in the source (an HLS encode start). */
  offset?: number;
  /** Time before the element can show a frame after the page opened. */
  readyAtMs?: number;
  /** Each seek makes the element wait this long (a transcode refilling its buffer). */
  seekWaitMs?: number;
  refusePlay?: boolean;
  /** Wire the HLS restart (the page's onSeekBeforeStart). */
  hls?: boolean;
  /** How long the stream restart takes before the new encode starts. */
  restartDelayMs?: number;
  clockReady?: () => boolean;
};

const BASE = 100_000;

function sim(o: Opts = {}) {
  let local = BASE;
  let server = BASE;
  let offset = o.offset ?? 0;
  let pos = o.startPos ?? 0; // source seconds
  let paused = true;
  let refuse = o.refusePlay ?? false;
  let ended = false;
  let waitingUntil = local + (o.readyAtMs ?? 0);
  let wasWaiting = false;
  const calls = { play: 0, seek: [] as { at: number; sec: number }[], restart: [] as { at: number; sec: number }[] };
  const reports: { at: number; state: string }[] = [];
  const blocked: boolean[] = [];
  const timers: { at: number; fn: () => void }[] = [];
  const handlers: Record<string, Set<(v: never) => void>> = {};
  const emit = (e: string, v: unknown) => {
    for (const h of [...(handlers[e] ?? [])]) (h as (v: unknown) => void)(v);
  };
  const t = () => local - BASE;
  const deps: PlayerSyncDeps = {
    controller: {
      play: () => {
        calls.play++;
        if (refuse) return void emit("blocked", true);
        if (paused) {
          paused = false;
          emit("blocked", false);
        }
      },
      pause: () => void (paused = true),
      seek: (s) => {
        calls.seek.push({ at: t(), sec: s });
        pos = Math.max(offset, s);
        if (o.seekWaitMs) waitingUntil = Math.max(waitingUntil, local + o.seekWaitMs);
      },
      setRate: () => {},
      getPosition: () => pos,
      isPaused: () => paused,
      on: ((e: string, h: (v: never) => void) => {
        (handlers[e] ??= new Set()).add(h);
        return () => void handlers[e].delete(h);
      }) as never,
    },
    serverNow: () => server,
    now: () => local,
    report: (r) => void reports.push({ at: t(), state: r.state }),
    setTimeout: (fn, ms) => (timers.push({ at: local + ms, fn }), timers.length),
    clearTimeout: () => {},
    setInterval: () => 1,
    clearInterval: () => {},
  };
  // The new hooks. On the old code these keys are ignored.
  const extra = deps as unknown as Record<string, unknown>;
  extra.offsetSec = () => offset;
  extra.onPlayBlocked = (b: boolean) => void blocked.push(b);
  if (o.clockReady) extra.clockReady = o.clockReady;
  if (o.hls) {
    extra.restartAt = (sec: number) => {
      calls.restart.push({ at: t(), sec });
      // The page re-requests the stream: the element is reloaded (paused, empty),
      // and a second later the new encode starts at `sec`.
      paused = true;
      waitingUntil = local + (o.restartDelayMs ?? 1000) + 500;
      timers.push({
        at: local + (o.restartDelayMs ?? 1000),
        fn: () => {
          offset = Math.floor(sec);
          pos = sec;
        },
      });
    };
  }
  const s = new RoomPlayerSync(deps);
  const step = (ms: number) => {
    for (let i = 0; i < ms; i += 250) {
      local += 250;
      server += 250;
      const waiting = local < waitingUntil;
      if (waiting !== wasWaiting) {
        emit("buffering", waiting);
        wasWaiting = waiting;
      }
      if (!paused && !waiting) pos += 0.25;
      for (const x of timers.filter((q) => q.at <= local)) {
        timers.splice(timers.indexOf(x), 1);
        x.fn();
      }
      s.tick();
    }
  };
  return {
    s,
    step,
    calls,
    reports,
    blocked,
    server: () => server,
    pos: () => pos,
    isPaused: () => paused,
    allowPlay: () => void (refuse = false),
    markEnded: () => {
      ended = true;
      paused = true;
      emit("ended", undefined);
    },
    wasEnded: () => ended,
    /** Where the room is, in seconds, if it started `sinceMs` ago at `anchorSec`. */
    now: () => local,
  };
}

const st = (o: Record<string, unknown>) =>
  ({
    room_id: "r", rev: 1, playing: true, anchor_pos_ms: 0, anchor_server_ms: 0, media_file_id: "m",
    hold: null, cmd: "play", by_user_id: "u", server_ms: 0, ...o,
  }) as never;

// ---- B1: a refused play() --------------------------------------------------------------------

test("B1 (probe D): a refused play() is retried by tick, never hard-seeks a paused element, and shows the Play control", () => {
  const k = sim({ refusePlay: true });
  k.s.start(st({ anchor_pos_ms: 0, anchor_server_ms: k.server() - 10_000 }));
  k.step(10_000);
  assert.ok(k.calls.play >= 20, `play() retried on ticks, got ${k.calls.play}`);
  assert.equal(k.calls.seek.length, 1, `only the join seek, got ${JSON.stringify(k.calls.seek)}`);
  assert.deepEqual(k.blocked.at(-1), true, "the page is told play is blocked");
  // The user clicks the local Play control: it only starts the element.
  k.allowPlay();
  (k.s as unknown as { playLocal: () => void }).playLocal();
  assert.equal(k.isPaused(), false);
  assert.equal(k.blocked.at(-1), false, "the control goes away once playing");
  k.step(5000);
  const expected = (k.server() - (BASE - 10_000)) / 1000; // room position, s
  assert.ok(Math.abs(k.pos() - expected) < 0.3, `converged: pos ${k.pos()} vs room ${expected}`);
});

test("B1: with no click at all, tick starts the element as soon as the browser allows play()", () => {
  const k = sim({ refusePlay: true });
  k.s.start(st({ anchor_pos_ms: 0, anchor_server_ms: k.server() - 1000 }));
  k.step(3000);
  assert.equal(k.isPaused(), true);
  k.allowPlay();
  k.step(500);
  assert.equal(k.isPaused(), false, "a later tick called play() again");
});

test("B1: tick does not call play() while the room is paused, held, not yet started, or the element ended", () => {
  const paused = sim();
  paused.s.start(st({ playing: false, anchor_pos_ms: 4000 }));
  const before = paused.calls.play;
  paused.step(3000);
  assert.equal(paused.calls.play, before, "room paused");
  assert.equal(paused.isPaused(), true);

  const held = sim();
  held.s.start(st({ playing: true, anchor_server_ms: held.server() - 100, hold: { reason: "buffering", since_ms: 1 } }));
  held.s.tick();
  const hb = held.calls.play;
  held.step(2000);
  assert.equal(held.calls.play, hb, "room held");

  const future = sim();
  future.s.start(st({ anchor_server_ms: future.server() + 5000 }));
  future.step(2000);
  assert.equal(future.calls.play, 0, "before the scheduled start");

  const ended = sim({ startPos: 0 });
  ended.s.start(st({ anchor_server_ms: ended.server() - 1000 }));
  ended.step(1000);
  const eb = ended.calls.play;
  ended.markEnded();
  ended.step(2000);
  assert.equal(ended.calls.play, eb, "an ended element is never restarted from 0");
});

test("B1: the Play control clears when the room pauses", () => {
  const k = sim({ refusePlay: true });
  k.s.start(st({ anchor_server_ms: k.server() - 1000 }));
  k.step(1000);
  assert.equal(k.blocked.at(-1), true);
  k.s.apply(st({ rev: 2, playing: false, anchor_pos_ms: 3000, cmd: "pause" }));
  assert.equal(k.blocked.at(-1), false);
});

// ---- B2: a room seek before the HLS encode start -------------------------------------------------

test("B2 (probe A): a room seek to before a resumed stream's start restarts the stream there, once, and converges", () => {
  const k = sim({ startPos: 30, offset: 30, hls: true });
  k.s.start(st({ anchor_pos_ms: 30_000, anchor_server_ms: k.server() }));
  k.step(5000);
  assert.equal(k.calls.restart.length, 0);
  k.s.apply(st({ rev: 2, anchor_pos_ms: 10_000, anchor_server_ms: k.server() + 1200, cmd: "seek" }));
  k.step(30_000);
  assert.equal(k.calls.restart.length, 1, `one restart, got ${JSON.stringify(k.calls.restart)}`);
  assert.equal(k.calls.restart[0].sec, 10);
  assert.deepEqual(
    k.calls.seek.filter((x) => x.sec < 30),
    [],
    "no seek into the clamp that replays 30 to 33 s",
  );
  const room = 10 + (k.server() - (BASE + 5000 + 1200)) / 1000;
  assert.ok(Math.abs(k.pos() - room) < 0.5, `landed with the room: pos ${k.pos()} vs ${room}`);
  assert.equal(k.isPaused(), false, "and is playing again (the reload paused the element)");
});

test("B2: a target just before the encode start (inside the tolerance) is a plain seek, not a restart", () => {
  const k = sim({ startPos: 30, offset: 30, hls: true });
  k.s.start(st({ anchor_pos_ms: 30_000, anchor_server_ms: k.server() }));
  k.step(2000);
  k.s.apply(st({ rev: 2, playing: false, anchor_pos_ms: 29_500, cmd: "pause" }));
  assert.equal(k.calls.restart.length, 0);
});

test("B2: a slow restart is asked for once, even though the scheduled start fires while it is still loading", () => {
  const k = sim({ startPos: 30, offset: 30, hls: true, restartDelayMs: 4000 });
  k.s.start(st({ anchor_pos_ms: 30_000, anchor_server_ms: k.server() }));
  k.step(2000);
  k.s.apply(st({ rev: 2, anchor_pos_ms: 10_000, anchor_server_ms: k.server() + 1200, cmd: "seek" }));
  k.step(3000); // the 1.2 s lead has passed; the new encode has not started
  assert.equal(k.calls.restart.length, 1, JSON.stringify(k.calls.restart));
  k.step(10_000);
  assert.equal(k.calls.restart.length, 1);
});

test("B2: a paused room seek before the start restarts there too", () => {
  const k = sim({ startPos: 30, offset: 30, hls: true });
  k.s.start(st({ playing: false, anchor_pos_ms: 30_000 }));
  k.s.apply(st({ rev: 2, playing: false, anchor_pos_ms: 5000, cmd: "seek" }));
  assert.deepEqual(k.calls.restart.map((r) => r.sec), [5]);
});

// ---- S1: the drift loop and the element's real waiting flag --------------------------------------

test("S1 (probe B): a transcode joiner with a slow first frame and costly seeks converges, no seek every 3 s", () => {
  const k = sim({ startPos: 60, readyAtMs: 6000, seekWaitMs: 2500 });
  k.s.start(st({ anchor_pos_ms: 0, anchor_server_ms: k.server() - 60_000 }));
  k.step(40_000);
  const room = (k.server() - (BASE - 60_000)) / 1000;
  assert.ok(k.calls.seek.length <= 3, `seeks: ${JSON.stringify(k.calls.seek)}`);
  assert.ok(Math.abs(k.pos() - room) < 0.5, `pos ${k.pos()} vs room ${room}`);
});

test("S1: no correction at all while the element reports waiting, even when the report label says catching_up", () => {
  const k = sim({ startPos: 60, readyAtMs: 20_000 });
  k.s.start(st({ anchor_pos_ms: 0, anchor_server_ms: k.server() - 60_000 }));
  k.step(15_000);
  assert.equal(k.calls.seek.length, 0, `seeks while waiting: ${JSON.stringify(k.calls.seek)}`);
});

test("S1 (probe C): seeks that cost nothing converge after the first correction", () => {
  const k = sim({ startPos: 60, readyAtMs: 6000 });
  k.s.start(st({ anchor_pos_ms: 0, anchor_server_ms: k.server() - 60_000 }));
  k.step(40_000);
  const room = (k.server() - (BASE - 60_000)) / 1000;
  assert.ok(k.calls.seek.length <= 2, `seeks: ${JSON.stringify(k.calls.seek)}`);
  assert.ok(Math.abs(k.pos() - room) < 0.5, `pos ${k.pos()} vs room ${room}`);
});

// ---- S3: the first clock offset -------------------------------------------------------------------

test("S3: sync does not start (no seek, no play) until the first clock offset exists", () => {
  let ready = false;
  const k = sim({ startPos: 0, clockReady: () => ready });
  k.s.start(st({ anchor_pos_ms: 5000, anchor_server_ms: k.server() - 1000 }));
  k.step(2000);
  assert.equal(k.calls.play, 0);
  assert.equal(k.calls.seek.length, 0);
  ready = true;
  k.step(500);
  assert.ok(k.calls.play >= 1, "started once the offset arrived");
  assert.equal(k.calls.seek.length, 1, "one seek, to the position computed with the real offset");
});

test("S3: a clock that never measures does not strand the player (starts after 5 s)", () => {
  const k = sim({ startPos: 0, clockReady: () => false });
  k.s.start(st({ anchor_pos_ms: 5000, anchor_server_ms: k.server() - 1000 }));
  k.step(4000);
  assert.equal(k.calls.play, 0);
  k.step(2000);
  assert.ok(k.calls.play >= 1);
});

test("S3: a room command that arrives while waiting for the clock is the state used when it starts", () => {
  let ready = false;
  const k = sim({ startPos: 0, clockReady: () => ready });
  k.s.start(st({ playing: true, anchor_pos_ms: 5000, anchor_server_ms: k.server() - 1000 }));
  k.s.apply(st({ rev: 2, playing: false, anchor_pos_ms: 9000, cmd: "pause" }));
  assert.equal(k.calls.play, 0);
  ready = true;
  k.step(500);
  assert.equal(k.isPaused(), true);
  assert.ok(Math.abs(k.pos() - 9) < 0.01);
});

// ---- the controller: a refused play() is a signal, not a swallowed error ---------------------------

class FakeEl {
  paused = true;
  currentTime = 0;
  playbackRate = 1;
  private l = new Map<string, Set<() => void>>();
  rejectWith: { name: string } | null = null;
  addEventListener(e: string, f: () => void) {
    if (!this.l.has(e)) this.l.set(e, new Set());
    this.l.get(e)!.add(f);
  }
  removeEventListener(e: string, f: () => void) {
    this.l.get(e)?.delete(f);
  }
  fire(e: string) {
    for (const f of [...(this.l.get(e) ?? [])]) f();
  }
  play() {
    if (this.rejectWith) return Promise.reject(this.rejectWith);
    this.paused = false;
    return Promise.resolve();
  }
  pause() {
    this.paused = true;
  }
}

test("controller: NotAllowedError on play() emits blocked; AbortError does not; `playing` clears it", async () => {
  const el = new FakeEl();
  const c = videoElementController(() => el as unknown as HTMLMediaElement, () => 0);
  const seen: boolean[] = [];
  (c.on as unknown as (e: string, h: (b: boolean) => void) => () => void)("blocked", (b) => void seen.push(b));
  el.rejectWith = { name: "AbortError" };
  c.play();
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(seen, []);
  el.rejectWith = { name: "NotAllowedError" };
  c.play();
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(seen, [true]);
  el.fire("playing");
  assert.deepEqual(seen, [true, false]);
});
