// The room session's lifecycle (spec Range C acceptance 2): a fresh snapshot (and invite list) on
// every return to the foreground, the stream closed and `away` after 30 s in the background (and not
// before), all driven by injected app-state events and a manual clock.
import { AWAY_AFTER_MS, RoomSession, type AppStateName, type SessionClient } from "../roomSession";
import type { RoomSnapshot } from "../rooms";

function snap(rev: number, over: Partial<RoomSnapshot["state"]> = {}): RoomSnapshot {
  return {
    room: {
      id: "r1",
      host_user_id: "u1",
      media_file_id: "m1",
      media_kind: "movie",
      title: "Clip",
      state: "open",
      everyone_controls: false,
      max_members: 8,
    },
    state: {
      room_id: "r1",
      rev,
      playing: false,
      anchor_pos_ms: 0,
      anchor_server_ms: 0,
      media_file_id: "m1",
      hold: null,
      cmd: null,
      by_user_id: null,
      server_ms: 0,
      ...over,
    },
    members: [],
    me: { user_id: "u2", is_host: false, has_control: false },
  };
}

function harness(Session: typeof RoomSession = RoomSession) {
  let now = 0;
  let timers: { at: number; fn: () => void; id: number }[] = [];
  let id = 1;
  const calls: string[] = [];
  let rev = 1;
  const client: SessionClient = {
    clientId: "c1",
    connect: () => calls.push("connect"),
    close: () => calls.push("close"),
    send: async () => snap(rev),
    report: async () => undefined,
    rooms: {
      current: async () => {
        calls.push("current");
        return snap(rev);
      },
      snapshot: async () => {
        calls.push("snapshot");
        return snap(rev);
      },
      invites: async () => {
        calls.push("invites");
        return { count: 0, items: [] };
      },
      create: async () => snap(rev),
      join: async () => snap(rev),
      decline: async () => undefined,
      leave: async () => undefined,
      messages: async () => ({ items: [], last_seq: 0 }),
      sendMessage: async () => {
        throw new Error("unused");
      },
      deleteMessage: async () => undefined,
      react: async () => undefined,
      queueAdd: async () => ({ queue: [], queue_rev: 0, next_media_file_id: null, handover_at_ms: null }),
      queueRemove: async () => ({ queue: [], queue_rev: 0, next_media_file_id: null, handover_at_ms: null }),
      queueMove: async () => ({ queue: [], queue_rev: 0, next_media_file_id: null, handover_at_ms: null }),
    },
  };
  const s = new Session({
    client,
    setTimeout: (fn, ms) => {
      const t = { at: now + ms, fn, id: id++ };
      timers.push(t);
      return t.id;
    },
    clearTimeout: (x) => {
      timers = timers.filter((t) => t.id !== x);
    },
  });
  const advance = (ms: number) => {
    now += ms;
    const due = timers.filter((t) => t.at <= now);
    timers = timers.filter((t) => t.at > now);
    for (const t of due) t.fn();
  };
  const flush = () => new Promise((r) => setImmediate(r));
  return {
    s,
    calls,
    advance,
    flush,
    setRev: (r: number) => {
      rev = r;
    },
    app: (st: AppStateName) => s.appState(st),
  };
}

async function started() {
  const h = harness();
  h.s.start();
  await h.flush();
  h.calls.length = 0;
  return h;
}

describe("foreground and background", () => {
  it("start connects, reads the current room and the invites", async () => {
    const h = harness();
    h.s.start();
    await h.flush();
    expect(h.calls).toEqual(["connect", "current", "invites"]);
    expect(h.s.state.view.snapshot?.state.rev).toBe(1);
  });

  it("a return to the foreground refetches the snapshot (by id) and the invites", async () => {
    const h = await started();
    h.app("background");
    h.advance(5_000);
    h.setRev(7);
    h.app("active");
    await h.flush();
    expect(h.calls).toEqual(["snapshot", "invites"]);
    expect(h.s.state.view.snapshot?.state.rev).toBe(7);
    expect(h.s.state.away).toBe(false);
  });

  it("30 s in the background closes the stream and marks this client away; not before", async () => {
    // Pin the value itself (Checker S-3): the steps below read the constant, so a changed one would pass.
    expect(AWAY_AFTER_MS).toBe(30_000);
    const h = await started();
    h.app("background");
    h.advance(AWAY_AFTER_MS - 1);
    expect(h.calls).toEqual([]);
    expect(h.s.state.away).toBe(false);
    h.advance(1);
    expect(h.calls).toEqual(["close"]);
    expect(h.s.state.away).toBe(true);
    expect(h.s.state.live).toBe(false);
  });

  it("back from away: reconnect, fresh snapshot, not away", async () => {
    const h = await started();
    h.app("background");
    h.advance(AWAY_AFTER_MS);
    h.calls.length = 0;
    h.setRev(9);
    h.app("active");
    await h.flush();
    expect(h.calls).toEqual(["connect", "snapshot", "invites"]);
    expect(h.s.state.away).toBe(false);
    expect(h.s.state.live).toBe(true);
    expect(h.s.state.view.snapshot?.state.rev).toBe(9);
  });

  it("a short trip to the background (inactive, then back) never closes the stream", async () => {
    const h = await started();
    h.app("inactive");
    h.app("background");
    h.advance(10_000);
    h.app("active");
    h.advance(AWAY_AFTER_MS * 2);
    await h.flush();
    expect(h.calls).not.toContain("close");
  });

  it("stop closes and forgets the room", async () => {
    const h = await started();
    h.s.stop();
    expect(h.calls).toEqual(["close"]);
    expect(h.s.state.view.snapshot).toBeNull();
  });
});

describe("live events", () => {
  it("room.state applies the next rev and snapshots on a gap", async () => {
    const h = await started();
    const s1 = h.s.state.view.snapshot!;
    h.s.handleEvent({ type: "room.state", data: { ...s1.state, rev: 2 } });
    expect(h.s.state.view.lastRev).toBe(2);
    h.s.handleEvent({ type: "room.state", data: { ...s1.state, rev: 5 } });
    await h.flush();
    expect(h.calls).toContain("snapshot");
  });
});

describe("negative control: a session without background handling fails the foreground test", () => {
  class NoBackground extends RoomSession {
    appState(next: AppStateName): void {
      if (next === "background") return;
      super.appState(next);
    }
  }
  it("never goes away after 30 s", async () => {
    const h = harness(NoBackground);
    h.s.start();
    await h.flush();
    h.app("background");
    h.advance(AWAY_AFTER_MS);
    expect(h.s.state.away).toBe(false);
  });
});
