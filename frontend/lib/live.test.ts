// node:test coverage for the live-channel web client: there is no client-to-server
// publish path (POST /api/live/command was removed).
//
// Run: node --test frontend/lib/live.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { LiveChannel } from "./live.ts";

test("LiveChannel has no send()", () => {
  const ch = new LiveChannel({ eventSourceFactory: () => { throw new Error("not opened"); } });
  assert.equal((ch as unknown as { send?: unknown }).send, undefined);
});

test("live.ts no longer mentions the command route, and its BFF route is gone", () => {
  const src = readFileSync(new URL("./live.ts", import.meta.url), "utf8");
  assert.equal(src.includes("/api/live/command"), false);
  assert.equal(existsSync(new URL("../app/api/live/command/route.ts", import.meta.url)), false);
});

// ---- Watch Together: client_id, refresh before reconnect, hub.bye, one channel per tab ----------

import { byeAction, createLiveManager, newClientId, type EventSourceLike } from "./live.ts";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

class FakeES implements EventSourceLike {
  static all: FakeES[] = [];
  onopen: EventSourceLike["onopen"] = null;
  onmessage: EventSourceLike["onmessage"] = null;
  onerror: EventSourceLike["onerror"] = null;
  listeners = new Map<string, (ev: MessageEvent) => void>();
  closed = false;
  url: string;
  constructor(url: string) {
    this.url = url;
    FakeES.all.push(this);
  }
  addEventListener(type: string, listener: (ev: MessageEvent) => void) {
    this.listeners.set(type, listener);
  }
  close() {
    this.closed = true;
  }
  open() {
    this.onopen?.call(this, new Event("open"));
  }
  frame(type: string, data: unknown = null) {
    const env = { type, data, ts: 1, id: `${type}-${FakeES.all.length}` };
    // like a real EventSource: a named event reaches only its own listener
    this.listeners.get(type)?.({ data: JSON.stringify(env) } as MessageEvent);
  }
  fail() {
    this.onerror?.call(this, new Event("error"));
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
async function until(cond: () => boolean, ms = 1000) {
  const end = Date.now() + ms;
  while (!cond()) {
    if (Date.now() > end) throw new Error("timed out");
    await sleep(2);
  }
}

function channel(over: Partial<ConstructorParameters<typeof LiveChannel>[0]> = {}) {
  FakeES.all = [];
  const log: string[] = [];
  const ch = new LiveChannel({
    baseBackoffMs: 20,
    maxBackoffMs: 20,
    refresh: async () => {
      log.push("refresh");
    },
    eventSourceFactory: (url) => {
      log.push("open");
      return new FakeES(url);
    },
    ...over,
  });
  return { ch, log };
}

test("the stream opens with this tab's client_id, the same one on every reconnect", async () => {
  const { ch } = channel();
  assert.match(ch.clientId, UUID_RE);
  ch.connect();
  assert.equal(FakeES.all[0].url, `/api/live?client_id=${ch.clientId}`);
  FakeES.all[0].fail();
  await until(() => FakeES.all.length === 2);
  assert.equal(FakeES.all[1].url, FakeES.all[0].url);
  ch.close();
  assert.match(newClientId(), UUID_RE);
  assert.notEqual(newClientId(), newClientId());
});

test("named events reach onEvent (an EventSource delivers a named event only to its own listener)", () => {
  const events: string[] = [];
  const { ch } = channel({ onEvent: (e) => events.push(e.type) });
  ch.connect();
  const es = FakeES.all[0];
  es.open();
  es.frame("hub.hello", { client_id: ch.clientId });
  es.frame("room.state", { rev: 1 });
  es.frame("library.scan_finished");
  assert.deepEqual(events, ["hub.hello", "room.state", "library.scan_finished"]);
  ch.close();
});

test("a 401 on the reconnect refreshes ONCE, then reconnects (no loop)", async () => {
  const { ch, log } = channel();
  ch.connect();
  FakeES.all[0].fail(); // the stream died (an expired cookie reads as an error too)
  await until(() => FakeES.all.length === 2);
  assert.deepEqual(log, ["open", "refresh", "open"]);
  FakeES.all[1].open();
  await sleep(60);
  assert.deepEqual(log, ["open", "refresh", "open"]);
  ch.close();
});

test("a refresh that fails is a failed attempt: backoff and try again, never a tight loop", async () => {
  let n = 0;
  const { ch, log } = channel({
    refresh: async () => {
      log2.push("refresh");
      if (++n === 1) throw new Error("offline");
    },
  });
  const log2: string[] = [];
  ch.connect();
  FakeES.all[0].fail();
  await until(() => FakeES.all.length === 2, 2000);
  assert.deepEqual(log2, ["refresh", "refresh"]);
  assert.equal(log.filter((x) => x === "open").length, 2);
  ch.close();
});

test("hub.bye token_expired refreshes and reconnects at once, without backoff", async () => {
  const byes: string[] = [];
  const { ch, log } = channel({ baseBackoffMs: 5000, maxBackoffMs: 5000, onBye: (r, a) => byes.push(`${r}:${a}`) });
  ch.connect();
  FakeES.all[0].open();
  FakeES.all[0].frame("hub.bye", { reason: "token_expired" });
  await until(() => FakeES.all.length === 2, 1000); // far under the 5 s backoff
  assert.deepEqual(log, ["open", "refresh", "open"]);
  assert.deepEqual(byes, ["token_expired:refresh_reconnect_now"]);
  FakeES.all[0].fail(); // the server then closes the old connection: ignored
  await sleep(30);
  assert.equal(FakeES.all.length, 2);
  ch.close();
});

test("hub.bye session_ended, user_inactive and replaced do not reconnect", async () => {
  for (const reason of ["session_ended", "user_inactive", "replaced"]) {
    const { ch, log } = channel();
    ch.connect();
    FakeES.all[0].open();
    FakeES.all[0].frame("hub.bye", { reason });
    FakeES.all[0].fail(); // the server closes the stream after the bye
    await sleep(80);
    assert.deepEqual(log, ["open"], reason);
    assert.equal(ch.getStatus(), "closed", reason);
    assert.equal(FakeES.all[0].closed, true, reason);
  }
});

test("hub.bye overflow reconnects with backoff (events were lost, not the seat)", async () => {
  const { ch, log } = channel({ baseBackoffMs: 60, maxBackoffMs: 60 });
  ch.connect();
  FakeES.all[0].open();
  FakeES.all[0].frame("hub.bye", { reason: "overflow" });
  await sleep(20);
  assert.equal(FakeES.all.length, 1, "backoff not over yet");
  await until(() => FakeES.all.length === 2, 1000);
  assert.deepEqual(log, ["open", "refresh", "open"]);
  ch.close();
});

test("byeAction maps every reason the server sends", () => {
  assert.equal(byeAction("token_expired"), "refresh_reconnect_now");
  assert.equal(byeAction("overflow"), "reconnect_backoff");
  assert.equal(byeAction("something_new"), "reconnect_backoff");
  for (const r of ["session_ended", "user_inactive", "replaced"]) assert.equal(byeAction(r), "stop");
});

test("close() during a pending refresh does not reopen", async () => {
  let release: () => void = () => {};
  const { ch, log } = channel({ refresh: () => new Promise<void>((r) => (release = r)) });
  ch.connect();
  FakeES.all[0].fail();
  await sleep(40);
  ch.close();
  release();
  await sleep(30);
  assert.deepEqual(log, ["open"]);
});

test("one channel per tab: shared by listeners, gated by enabled, closed with the last listener", () => {
  const made: { opts: Parameters<typeof LiveChannel.prototype.connect>; closed: boolean; connected: number }[] = [];
  const mgr = createLiveManager((opts) => {
    const rec = { opts: [] as never, closed: false, connected: 0, o: opts };
    made.push(rec as never);
    return {
      clientId: opts.clientId as string,
      connect: () => void rec.connected++,
      close: () => void (rec.closed = true),
      getStatus: () => "open" as const,
    };
  });
  const a: string[] = [];
  const b: string[] = [];
  const offA = mgr.subscribe((e) => a.push(e.type));
  assert.equal(made.length, 0, "not enabled yet: no stream");
  mgr.setEnabled(true);
  assert.equal(made.length, 1);
  const offB = mgr.subscribe((e) => b.push(e.type));
  assert.equal(made.length, 1, "two listeners share one channel");
  const o = (made[0] as unknown as { o: { onEvent: (e: unknown) => void; clientId: string } }).o;
  assert.equal(o.clientId, mgr.clientId());
  o.onEvent({ type: "room.state", data: null, ts: 0, id: "1" });
  assert.deepEqual([a, b], [["room.state"], ["room.state"]]);
  offA();
  assert.equal(made[0].closed, false);
  mgr.setEnabled(false);
  assert.equal(made[0].closed, true, "disabled closes it");
  mgr.setEnabled(true);
  assert.equal(made.length, 2, "re-enabled opens a new one for the remaining listener");
  offB();
  assert.equal(made[1].closed, true, "the last listener closes it");
});
