// RoomPlayerSync on a fake app PlayerController and a manual clock (spec 3.2, 3.4, 3.5): the scheduled
// start, pause at the anchor, a late joiner's seek, the rate nudge and the hard seek, and the
// ready / buffering / catching_up reports. VideoPlayer drives the real `videoController` through it.
import type { PlayerEvent, PlayerEventMap } from "@/player/playerController";
import { RoomPlayerSync } from "../roomPlayerSync";
import type { RoomStateData } from "../rooms";

function harness(opts: { clockReady?: boolean } = {}) {
  let now = 1_000_000;
  let pos = 0; // source seconds
  let paused = true;
  let rate = 1;
  const log: string[] = [];
  const reports: { state: string; pos_ms: number }[] = [];
  const handlers: { [K in PlayerEvent]: ((p: PlayerEventMap[K]) => void)[] } = { position: [], buffering: [], ended: [] };
  type T = { at: number; fn: () => void; id: number; every?: number };
  let timers: T[] = [];
  let id = 1;
  const add = (fn: () => void, ms: number, every?: number) => {
    const t = { at: now + ms, fn, id: id++, every };
    timers.push(t);
    return t.id;
  };
  const clear = (x: unknown) => {
    timers = timers.filter((t) => t.id !== x);
  };
  let clockReady = opts.clockReady ?? true;
  const sync = new RoomPlayerSync({
    controller: {
      play: () => {
        paused = false;
        log.push("play");
      },
      pause: () => {
        paused = true;
        log.push("pause");
      },
      seek: (s) => {
        pos = s;
        log.push(`seek ${s}`);
      },
      setRate: (r) => {
        rate = r;
      },
      getPosition: () => pos,
      isPaused: () => paused,
      on: (e, h) => {
        (handlers[e] as unknown[]).push(h);
        return () => undefined;
      },
    },
    serverNow: () => now,
    now: () => now,
    report: (r) => reports.push({ state: r.state, pos_ms: r.pos_ms }),
    setTimeout: (fn, ms) => add(fn, ms),
    clearTimeout: clear,
    setInterval: (fn, ms) => add(fn, ms, ms),
    clearInterval: clear,
    clockReady: () => clockReady,
  });
  /** Advance the clock; a playing player moves at its rate. */
  const advance = (ms: number) => {
    const end = now + ms;
    for (;;) {
      timers.sort((a, b) => a.at - b.at);
      const t = timers[0];
      if (!t || t.at > end) break;
      if (!paused) pos += ((t.at - now) / 1000) * rate;
      now = t.at;
      if (t.every) t.at += t.every;
      else timers = timers.filter((x) => x !== t);
      t.fn();
    }
    if (!paused) pos += ((end - now) / 1000) * rate;
    now = end;
  };
  const state = (over: Partial<RoomStateData>): RoomStateData => ({
    room_id: "r1",
    rev: 1,
    playing: false,
    anchor_pos_ms: 0,
    anchor_server_ms: now,
    media_file_id: "m1",
    hold: null,
    cmd: null,
    by_user_id: null,
    server_ms: now,
    ...over,
  });
  return {
    sync,
    log,
    reports,
    advance,
    state,
    now: () => now,
    pos: () => pos,
    setPos: (s: number) => {
      pos = s;
    },
    paused: () => paused,
    rate: () => rate,
    buffering: (b: boolean) => handlers.buffering.forEach((h) => h(b)),
    setClockReady: (b: boolean) => {
      clockReady = b;
    },
  };
}

describe("RoomPlayerSync (app)", () => {
  it("paused room: pauses at the anchor", () => {
    const h = harness();
    h.sync.start(h.state({ playing: false, anchor_pos_ms: 42_000 }));
    expect(h.paused()).toBe(true);
    expect(h.pos()).toBe(42);
  });

  it("scheduled start: waits at the anchor, then plays at anchor_server_ms", () => {
    const h = harness();
    h.sync.start(h.state({ playing: false }));
    h.sync.apply(h.state({ rev: 2, playing: true, anchor_pos_ms: 10_000, anchor_server_ms: h.now() + 1200 }));
    expect(h.paused()).toBe(true);
    expect(h.pos()).toBe(10);
    h.advance(1199);
    expect(h.paused()).toBe(true);
    h.advance(1);
    expect(h.paused()).toBe(false);
  });

  it("late joiner: seeks to where the room is and plays", () => {
    const h = harness();
    const st = h.state({ playing: true, anchor_pos_ms: 0, anchor_server_ms: h.now() - 60_000 });
    h.sync.start(st);
    expect(h.pos()).toBe(60);
    expect(h.paused()).toBe(false);
  });

  it("a small drift is nudged with the rate, a big one is a hard seek", () => {
    const h = harness();
    h.sync.start(h.state({ playing: true, anchor_pos_ms: 0, anchor_server_ms: h.now() }));
    h.advance(6000); // out of the transition quiet window and the seek grace
    h.setPos(h.pos() - 0.5); // 500 ms behind
    h.advance(1000);
    expect(h.rate()).toBeGreaterThan(1);
    expect(h.rate()).toBeLessThanOrEqual(1.05);
    h.setPos(h.pos() - 5); // 5 s behind
    h.log.length = 0;
    h.advance(1000);
    expect(h.log.some((l) => l.startsWith("seek"))).toBe(true);
  });

  it("reports buffering after the debounce while the player waits, ready again after", () => {
    const h = harness();
    h.sync.start(h.state({ playing: true, anchor_pos_ms: 0, anchor_server_ms: h.now() }));
    h.advance(6000);
    h.buffering(true);
    h.advance(1000);
    expect(h.reports.at(-1)?.state).toBe("buffering");
    h.buffering(false);
    h.advance(1000);
    expect(h.reports.at(-1)?.state).toBe("ready");
  });

  it("does not move the player until the server clock is known (or 5 s pass)", () => {
    const h = harness({ clockReady: false });
    h.sync.start(h.state({ playing: true, anchor_pos_ms: 0, anchor_server_ms: h.now() - 30_000 }));
    expect(h.log).toEqual([]);
    h.advance(5000);
    expect(h.log).toContain("play");
  });

  it("stop resets the rate", () => {
    const h = harness();
    h.sync.start(h.state({ playing: true }));
    h.sync.stop();
    expect(h.rate()).toBe(1);
  });
});
