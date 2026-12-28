// node:test: Watch Together chat on the web. The cleaner against the server's
// vectors (room-chat.cases.json, checked by the backend suite too), the chat
// reducer (seq order, gaps, tombstones, reactions), the store's send path, and the
// chat UI rendered to strings with the spec 10.3 payloads in every name and body.
//
// Run: node --import ./scripts/register-ts-loader.mjs --test lib/room-chat.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  BODY_MAX_CHARS,
  checkBody,
  chatFromSnapshot,
  chatWithPage,
  cleanBody,
  EMPTY_CHAT,
  KEEP_MESSAGES,
  mergeMessages,
  pruneReactions,
  REACTION_IDS,
  REACTION_SHOW_MS,
  reduceChatEvent,
  type ChatMessage,
  type ChatView,
} from "./room-chat.ts";
import * as Rooms from "./rooms.ts";
import { createRoomsApi, EMPTY_VIEW, reduceEvent, withSnapshot, type Http, type RoomSnapshot } from "./rooms.ts";
import { createRoomStore, type RoomStoreDeps } from "./room-store.ts";
import { ApiError } from "./client-api.ts";
import { RoomChat } from "../components/RoomChat.tsx";
import { AdminRoomChat, RoomsCard } from "../components/admin/RoomsCard.tsx";

const CASES: ({ in: string; out: string } | { in: string; error: string })[] = JSON.parse(
  readFileSync(new URL("./room-chat.cases.json", import.meta.url), "utf8"),
);

test("the cleaner matches every server vector", () => {
  assert.ok(CASES.length >= 25);
  for (const c of CASES) {
    const r = checkBody(c.in);
    if ("error" in c) assert.deepEqual(r, { ok: false, code: c.error }, JSON.stringify(c.in).slice(0, 40));
    else assert.deepEqual(r, { ok: true, body: c.out }, JSON.stringify(c.in).slice(0, 40));
  }
});

test("render-side clean cuts instead of refusing, and empties a non-string", () => {
  assert.equal(Array.from(cleanBody("x".repeat(900))).length, BODY_MAX_CHARS);
  assert.ok(new TextEncoder().encode(cleanBody("\u{1F600}".repeat(600))).length <= 2000);
  assert.equal(cleanBody(undefined), "");
  assert.equal(cleanBody({ toString: () => "<b>" }), "");
  assert.equal(cleanBody("a\u202eb\n\n\nc"), "ab\nc");
});

// ---- reducer ----------------------------------------------------------------------------------------
const msg = (seq: number, over: Partial<ChatMessage> = {}): ChatMessage => ({
  room_id: "r1", id: `m${seq}`, seq, user_id: "u1", display_name: "Ann", body: `b${seq}`,
  created_at: null, deleted: false, ...over,
});
const chat = (messages: ChatMessage[] = [], lastSeq = messages.at(-1)?.seq ?? 0): ChatView => ({
  roomId: "r1", messages, lastSeq, reactions: [], tombstones: [],
});

test("a message in order is appended with no fetch; a gap asks for the missing seqs", () => {
  let out = reduceChatEvent(chat([msg(1), msg(2)]), { type: "room.message", data: msg(3) }, 0);
  assert.deepEqual(out.view.messages.map((m) => m.seq), [1, 2, 3]);
  assert.equal(out.effect, "none");
  out = reduceChatEvent(out.view, { type: "room.message", data: msg(7) }, 0);
  assert.equal(out.effect, "fetch");
  assert.equal(out.afterSeq, 3);
  assert.equal(out.view.lastSeq, 3);                       // the cursor stays below the hole
  assert.deepEqual(out.view.messages.map((m) => m.seq), [1, 2, 3, 7]);
});

test("a repeated seq replaces, a tombstone never comes back, other rooms are ignored", () => {
  let v = chat([msg(1), msg(2)]);
  v = reduceChatEvent(v, { type: "room.message_deleted", data: { room_id: "r1", id: "m2", seq: 2 } }, 0).view;
  assert.deepEqual(v.messages[1], { ...msg(2), body: "", deleted: true });
  v = reduceChatEvent(v, { type: "room.message", data: msg(2) }, 0).view;     // a late replay
  assert.equal(v.messages[1].deleted, true);
  const other = reduceChatEvent(v, { type: "room.message", data: msg(3, { room_id: "r2" }) }, 0);
  assert.equal(other.view, v);
  assert.equal(mergeMessages([], [msg(0), { ...msg(4), seq: 1.5 } as ChatMessage]).length, 0);
});

test("only the newest messages are kept in memory", () => {
  const many = Array.from({ length: KEEP_MESSAGES + 30 }, (_, i) => msg(i + 1));
  const kept = mergeMessages([], many);
  assert.equal(kept.length, KEEP_MESSAGES);
  assert.equal(kept[0].seq, 31);
});

test("bodies and names from events are cleaned on the way in", () => {
  const v = reduceChatEvent(chat(), {
    type: "room.message",
    data: msg(1, { body: "hi\u202e\u200b<b>x</b>", display_name: "<i>A\u202en</i>\n" }),
  }, 0).view;
  assert.equal(v.messages[0].body, "hi<b>x</b>");
  assert.equal(v.messages[0].display_name, "<i>An</i>");
  const deleted = reduceChatEvent(chat(), { type: "room.message", data: msg(1, { deleted: true, body: "leak" }) }, 0).view;
  assert.equal(deleted.messages[0].body, "");
});

test("reactions: only allowlisted ids, shown for a few seconds", () => {
  let v = reduceChatEvent(chat(), { type: "room.reaction", data: { room_id: "r1", user_id: "u2", emoji_id: "heart" } }, 1000).view;
  v = reduceChatEvent(v, { type: "room.reaction", data: { room_id: "r1", user_id: "u2", emoji_id: "<img>" } }, 1000).view;
  v = reduceChatEvent(v, { type: "room.reaction", data: { room_id: "r1", user_id: "u2", emoji_id: "__proto__" } }, 1000).view;
  assert.deepEqual(v.reactions.map((r) => r.emoji_id), ["heart"]);
  assert.equal(pruneReactions(v, 1000 + REACTION_SHOW_MS - 1), v);
  assert.deepEqual(pruneReactions(v, 1000 + REACTION_SHOW_MS).reactions, []);
  assert.deepEqual(REACTION_IDS, ["heart", "laugh", "wow", "clap", "fire", "sad", "thumbs_up", "eyes"]);
});

// ---- the room view keeps chat across command replies --------------------------------------------------
function snap(chatPart?: RoomSnapshot["chat"]): RoomSnapshot {
  return {
    room: { id: "r1", host_user_id: "u0", media_file_id: "f", media_kind: "movie", title: "T", state: "open", everyone_controls: false, max_members: 6 },
    state: { room_id: "r1", rev: 1, playing: false, anchor_pos_ms: 0, anchor_server_ms: 0, media_file_id: "f", hold: null, cmd: null, by_user_id: null, server_ms: 0 },
    members: [],
    me: { user_id: "u0", is_host: true, has_control: true },
    ...(chatPart ? { chat: chatPart } : {}),
  };
}

test("withSnapshot: a snapshot with chat seeds it, a command reply keeps it, leaving clears it", () => {
  let v = withSnapshot(EMPTY_VIEW, snap({ messages: [msg(1), msg(2)], last_seq: 2 }));
  assert.deepEqual(v.chat.messages.map((m) => m.seq), [1, 2]);
  assert.equal("chat" in (v.snapshot as object), false);
  v = withSnapshot(v, snap());
  assert.equal(v.chat.messages.length, 2);
  const ev = reduceEvent(v, { type: "room.message", data: msg(3) }, 0);
  assert.equal(ev.view.chat.lastSeq, 3);
  assert.equal(ev.effect, "none");
  const gap = reduceEvent(ev.view, { type: "room.message", data: msg(9) }, 0);
  assert.deepEqual([gap.effect, gap.afterSeq], ["chat", 3]);
  assert.deepEqual(withSnapshot(v, null).chat, EMPTY_CHAT);
  const ended = reduceEvent(v, { type: "room.ended", data: { room_id: "r1" } });
  assert.deepEqual(ended.view.chat, EMPTY_CHAT);
});

// ---- the store ----------------------------------------------------------------------------------------
function kit(
  post: (path: string, body?: unknown) => unknown,
  opts: { messages?: (path: string) => unknown; current?: () => unknown } = {},
) {
  const calls: { method: string; path: string; body?: unknown }[] = [];
  const http: Http = {
    get: async <T,>(path: string) => {
      calls.push({ method: "GET", path });
      if (path === "/api/rooms/current") return (opts.current ? opts.current() : snap({ messages: [msg(1)], last_seq: 1 })) as T;
      if (path.startsWith("/api/rooms/r1/messages")) {
        return (opts.messages ? opts.messages(path) : { items: [msg(2), msg(3)], last_seq: 3 }) as T;
      }
      return { count: 0, items: [] } as T;
    },
    post: async <T,>(path: string, body?: unknown) => (calls.push({ method: "POST", path, body }), post(path, body) as T),
    patch: async <T,>() => ({}) as T,
    del: async <T,>(path: string) => (calls.push({ method: "DELETE", path }), undefined as T),
  };
  const listeners = new Set<(e: { type: string; data: unknown; ts: number; id: string }) => void>();
  const deps: RoomStoreDeps = {
    api: createRoomsApi(http),
    live: { subscribe: (l) => (listeners.add(l), () => void listeners.delete(l)), setEnabled: () => {}, clientId: () => "c" },
    sampleClock: async () => ({ rttMs: 10, offsetMs: 0 }),
    now: () => 5000,
    setInterval: () => 1,
    clearInterval: () => {},
    onForeground: () => () => {},
  };
  const store = createRoomStore(deps);
  const emit = (type: string, data: unknown) => listeners.forEach((l) => l({ type, data, ts: 0, id: type }));
  return { store, calls, emit };
}
const tick = () => new Promise((r) => setTimeout(r, 5));

test("store: an empty or too-long message never leaves the tab", async () => {
  const k = kit(() => msg(2));
  k.store.start();
  await tick();
  assert.equal(await k.store.sendMessage(" \u200b\n "), false);
  assert.equal(k.store.getState().chatError, "Type a message");
  assert.equal(await k.store.sendMessage("y".repeat(501)), false);
  assert.equal(k.store.getState().chatError, "Message is too long");
  assert.equal(k.calls.filter((c) => c.method === "POST").length, 0);
  assert.equal(await k.store.sendMessage("  hi\u202e  "), true);
  assert.deepEqual(k.calls.filter((c) => c.method === "POST"), [{ method: "POST", path: "/api/rooms/r1/messages", body: { body: "hi" } }]);
  assert.deepEqual(k.store.getState().view.chat.messages.map((m) => m.seq), [1, 2]);
  assert.equal(k.store.getState().chatError, null);
});

test("store: chat_full and a 429 get their labels", async () => {
  let n = 0;
  const k = kit(() => {
    n++;
    throw n === 1 ? new ApiError(409, "chat_full") : new ApiError(429, null);
  });
  k.store.start();
  await tick();
  await k.store.sendMessage("x");
  assert.equal(k.store.getState().chatError, "Chat is full");
  await k.store.sendMessage("x");
  assert.equal(k.store.getState().chatError, "Too fast, wait a moment");
});

test("store: a seq gap fetches after the last seen seq; delete and react hit their routes", async () => {
  const k = kit(() => undefined);
  k.store.start();
  await tick();
  k.emit("room.message", msg(3));
  await tick();
  assert.ok(k.calls.some((c) => c.path === "/api/rooms/r1/messages?after_seq=1&limit=100"));
  assert.deepEqual(k.store.getState().view.chat.messages.map((m) => m.seq), [1, 2, 3]);
  await k.store.deleteMessage("m1");
  assert.ok(k.calls.some((c) => c.method === "DELETE" && c.path === "/api/rooms/r1/messages/m1"));
  assert.equal(k.store.getState().view.chat.messages[0].deleted, true);
  await k.store.react("clap");
  assert.ok(k.calls.some((c) => c.path === "/api/rooms/r1/reactions" && (c.body as { emoji_id: string }).emoji_id === "clap"));
});

// ---- Fix round 1: tombstones survive out-of-order responses and reconnects; gaps drain ------------------
const secret = (seq: number) => msg(seq, { body: `secret-${seq}` });

test("a delete that arrives before a stale page is not undone by the page", () => {
  let v = chatFromSnapshot("r1", { messages: [msg(1)], last_seq: 1 }, EMPTY_CHAT);
  v = reduceChatEvent(v, { type: "room.message_deleted", data: { room_id: "r1", id: "m2", seq: 2 } }, 0).view;
  v = chatWithPage(v, "r1", { items: [secret(2)], last_seq: 2 });        // the in-flight page lands later
  const m2 = v.messages.find((m) => m.seq === 2);
  assert.deepEqual([m2?.deleted, m2?.body], [true, ""]);
  assert.ok(!JSON.stringify(v).includes("secret-2"));
});

test("a delete that arrives before the message event is not undone by it either", () => {
  let v = chat([msg(1)]);
  v = reduceChatEvent(v, { type: "room.message_deleted", data: { room_id: "r1", id: "m2", seq: 2 } }, 0).view;
  v = reduceChatEvent(v, { type: "room.message", data: secret(2) }, 0).view;
  assert.deepEqual([v.messages[1].deleted, v.messages[1].body], [true, ""]);
  assert.ok(!JSON.stringify(v).includes("secret-2"));
});

test("store: a delete event that lands before the send reply wins over the reply", async () => {
  let release!: (v: unknown) => void;
  const k = kit(() => new Promise((r) => { release = r; }));
  k.store.start();
  await tick();
  const sent = k.store.sendMessage("secret-2");
  await tick();
  k.emit("room.message_deleted", { room_id: "r1", id: "m2", seq: 2 });
  release(secret(2));
  assert.equal(await sent, true);
  const m2 = k.store.getState().view.chat.messages.find((m) => m.seq === 2);
  assert.deepEqual([m2?.deleted, m2?.body], [true, ""]);
  assert.ok(!JSON.stringify(k.store.getState().view.chat).includes("secret-2"));
});

test("store: a delete event that lands before a gap page wins over the page", async () => {
  const k = kit(() => undefined, { messages: () => ({ items: [secret(2), secret(3)], last_seq: 3 }) });
  k.store.start();
  await tick();
  k.emit("room.message_deleted", { room_id: "r1", id: "m2", seq: 2 });
  k.emit("room.message", secret(3));                       // gap: seq 2 is missing, the page fills it
  await tick();
  const held = k.store.getState().view.chat.messages;
  assert.deepEqual(held.map((m) => [m.seq, m.deleted]), [[1, false], [2, true], [3, false]]);
  assert.equal(held[1].body, "");
});

test("a reconnect snapshot of the newest 50 does not keep an older message that was deleted meanwhile", () => {
  const first50 = Array.from({ length: 50 }, (_, i) => secret(i + 1));
  let v = chatFromSnapshot("r1", { messages: first50, last_seq: 50 }, EMPTY_CHAT);
  // while the stream was down: message 1 was deleted and 50 more were sent; the snapshot is 51..100
  const next50 = Array.from({ length: 50 }, (_, i) => secret(i + 51));
  v = chatFromSnapshot("r1", { messages: next50, last_seq: 100 }, v);
  assert.equal(v.messages.find((m) => m.seq === 1), undefined);
  assert.ok(!JSON.stringify(v.messages.filter((m) => m.seq < 51)).includes("secret-"));
  assert.deepEqual([v.messages[0].seq, v.messages.at(-1)?.seq, v.lastSeq], [51, 100, 100]);
});

test("a reconnect snapshot is the truth inside its window, and keeps a newer event that overtook it", () => {
  const held = Array.from({ length: 60 }, (_, i) => secret(i + 1));
  let v = chatFromSnapshot("r1", { messages: held, last_seq: 60 }, EMPTY_CHAT);
  v = reduceChatEvent(v, { type: "room.message", data: secret(61) }, 0).view;
  // snapshot taken before 61 was sent: window 11..60, with message 55 deleted meanwhile
  const win = Array.from({ length: 50 }, (_, i) => (i + 11 === 55 ? msg(55, { deleted: true, body: "" }) : secret(i + 11)));
  v = chatFromSnapshot("r1", { messages: win, last_seq: 60 }, v);
  assert.equal(v.messages.find((m) => m.seq === 55)?.deleted, true);
  assert.equal(v.messages.find((m) => m.seq === 55)?.body, "");
  assert.equal(v.messages.find((m) => m.seq === 10), undefined);
  assert.equal(v.messages.find((m) => m.seq === 61)?.body, "secret-61");
  assert.equal(v.lastSeq, 61);
});

test("withSnapshot keeps tombstones across a reconnect snapshot of the same room", () => {
  let v = withSnapshot(EMPTY_VIEW, snap({ messages: [msg(1), msg(2)], last_seq: 2 }));
  v = reduceEvent(v, { type: "room.message_deleted", data: { room_id: "r1", id: "m2", seq: 2 } }, 0).view;
  v = withSnapshot(v, snap({ messages: [msg(1), secret(2)], last_seq: 2 }));          // a stale snapshot body
  assert.deepEqual([v.chat.messages[1].deleted, v.chat.messages[1].body], [true, ""]);
});

// ---- gap recovery past one page ------------------------------------------------------------------------
function serverRows(n: number): ChatMessage[] {
  return Array.from({ length: n }, (_, i) => msg(i + 1));
}
function pager(rows: () => ChatMessage[], failOn?: () => boolean) {
  const seen: string[] = [];
  const fn = (path: string) => {
    seen.push(path);
    if (failOn?.()) throw new ApiError(500, null);
    const q = new URL(path, "http://x").searchParams;
    const after = Number(q.get("after_seq")), limit = Number(q.get("limit"));
    const all = rows();
    return { items: all.filter((m) => m.seq > after).slice(0, limit), last_seq: all.length };
  };
  return { fn, seen };
}

test("store: a gap of 249 messages is drained page by page, nothing in the middle is lost", async () => {
  const p = pager(() => serverRows(250));
  const k = kit(() => undefined, { messages: p.fn });
  k.store.start();
  await tick();
  k.emit("room.message", msg(250));
  await tick();
  await tick();
  assert.deepEqual(p.seen, [
    "/api/rooms/r1/messages?after_seq=1&limit=100",
    "/api/rooms/r1/messages?after_seq=101&limit=100",
    "/api/rooms/r1/messages?after_seq=201&limit=100",
  ]);
  const c = k.store.getState().view.chat;
  const seqs = c.messages.map((m) => m.seq);
  assert.deepEqual(seqs, Array.from({ length: KEEP_MESSAGES }, (_, i) => 51 + i));   // newest 200, contiguous
  assert.equal(c.lastSeq, 250);
});

test("store: a page that fails mid-gap leaves the cursor at the last contiguous seq, and the next event resumes there", async () => {
  let n = 0;
  let rows = 250;
  const p = pager(() => serverRows(rows), () => ++n === 2);
  const k = kit(() => undefined, { messages: p.fn });
  k.store.start();
  await tick();
  k.emit("room.message", msg(250));
  await tick();
  await tick();
  assert.equal(k.store.getState().view.chat.lastSeq, 101);        // page 1 landed (2..101), page 2 failed
  rows = 251;
  k.emit("room.message", msg(251));
  await tick();
  await tick();
  assert.equal(p.seen[2], "/api/rooms/r1/messages?after_seq=101&limit=100");
  const c = k.store.getState().view.chat;
  assert.equal(c.lastSeq, 251);
  const seqs = c.messages.map((m) => m.seq);
  assert.deepEqual(seqs, Array.from({ length: seqs.length }, (_, i) => seqs[0] + i));
  assert.equal(seqs.at(-1), 251);
});

test("store: our own send reply past a hole fetches the hole instead of skipping it", async () => {
  const p = pager(() => serverRows(40));
  const k = kit(() => msg(40), { messages: p.fn });
  k.store.start();
  await tick();
  assert.equal(await k.store.sendMessage("hello"), true);
  await tick();
  assert.equal(p.seen[0], "/api/rooms/r1/messages?after_seq=1&limit=100");
  const c = k.store.getState().view.chat;
  assert.deepEqual(c.messages.map((m) => m.seq), Array.from({ length: 40 }, (_, i) => i + 1));
  assert.equal(c.lastSeq, 40);
});

// ---- admin: every retained row is reachable, the delete confirm says permanent ------------------------------
test("admin chat loads every page until exhausted, past 2,500 rows with tombstones counted", async () => {
  const fetchAll = (Rooms as unknown as {
    fetchAllMessages: (getPage: (afterSeq: number) => Promise<{ items: ChatMessage[]; last_seq: number }>) => Promise<ChatMessage[]>;
  }).fetchAllMessages;
  const rows: ChatMessage[] = Array.from({ length: 2650 }, (_, i) => (i % 3 === 0 ? msg(i + 1, { deleted: true, body: "" }) : msg(i + 1)));
  let pages = 0;
  const got = await fetchAll(async (after) => {
    pages += 1;
    return { items: rows.filter((m) => m.seq > after).slice(0, 100), last_seq: rows.length };
  });
  assert.equal(got.length, 2650);
  assert.equal(pages, 27);
  const late = got.find((m) => m.seq === 2640);
  assert.equal(late?.id, "m2640");
  // a page that never advances ends the load instead of looping
  const stuck = await fetchAll(async () => ({ items: rows.slice(0, 100), last_seq: 9999 }));
  assert.ok(stuck.length <= 100);
});

test("the admin page uses the paged loader (no fixed page cap) and a permanent-delete confirm", () => {
  const src = readFileSync(new URL("../app/admin/rooms/page.tsx", import.meta.url), "utf8");
  assert.ok(src.includes("fetchAllMessages("), "admin page must load every page");
  assert.equal(/i < 25/.test(src), false);
  assert.ok(src.includes('"Permanently delete this room and all its chat? This cannot be undone."'));
  assert.equal(src.includes('"Delete this room and its chat?"'), false);
});

// ---- render: payloads are text ----------------------------------------------------------------------
const PAYLOADS = ["<img src=x onerror=alert(1)>", "<script>alert(1)</script>", "javascript:alert(1)", "\"'><svg onload=1>"];
const FORBIDDEN = ["<img src=x", "<script>alert", "<svg onload", "href=", "<a "];
const esc = (t: string) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
function inert(html: string, payload: string, where: string) {
  for (const bad of FORBIDDEN) assert.equal(html.includes(bad), false, `${where}: ${bad}`);
  assert.ok(html.includes(esc(payload)), `${where}: payload not shown as text`);
}
const noop = () => {};

for (const p of PAYLOADS) {
  test(`chat drawer: ${p.slice(0, 14)} as a body and a name renders as text`, () => {
    const v = chat([msg(1, { body: p, display_name: p }), msg(2, { user_id: "me", body: "mine\nnext" })]);
    const html = renderToStaticMarkup(h(RoomChat, {
      chat: v, me: "me", names: new Map([["u1", p]]), open: true, onToggle: noop,
      actions: { send: async () => true, remove: noop, react: noop },
    }));
    inert(html, p, "drawer");
    assert.ok(html.includes("mine\nnext"));
    assert.equal((html.match(/>Delete</g) ?? []).length, 1);                    // own message only
  });

  test(`admin chat panel: ${p.slice(0, 14)} renders as text`, () => {
    const html = renderToStaticMarkup(h(AdminRoomChat, {
      chat: { roomId: "r1", items: [msg(1, { body: p, display_name: p }), msg(2, { deleted: true, body: "" })] },
      onDelete: noop, onClose: noop,
    }));
    inert(html, p, "admin chat");
    assert.ok(html.includes("Message deleted"));
  });
}

test("chat drawer: a tombstone shows as deleted, and a closed drawer shows no messages", () => {
  const v = chat([msg(1, { deleted: true, body: "" })]);
  const open = renderToStaticMarkup(h(RoomChat, { chat: v, me: "u1", names: new Map(), open: true, onToggle: noop, actions: { send: async () => true, remove: noop, react: noop } }));
  assert.ok(open.includes("Message deleted") && !open.includes(">Delete<"));
  const closed = renderToStaticMarkup(h(RoomChat, { chat: v, me: "u1", names: new Map(), open: false, onToggle: noop, actions: { send: async () => true, remove: noop, react: noop } }));
  assert.equal(closed.includes("chat-list"), false);
  assert.equal((closed.match(/aria-label="(heart|laugh|wow|clap|fire|sad|thumbs up|eyes)"/g) ?? []).length, 8);
});

test("admin card: Delete room only on an ended room, message counts shown", () => {
  const base = { host: { id: "h", display_name: "H" }, title: "T", media_kind: "movie", ended_reason: null, members: 1, created_at: null, ended_at: null };
  const html = renderToStaticMarkup(h(RoomsCard, {
    rooms: [{ ...base, id: "a", state: "open", messages: 7 }, { ...base, id: "b", state: "ended", ended_reason: "host", messages: 0 }],
    settings: { enabled: true, max_members: 6 }, onSettings: noop, onEnd: noop, onMessages: noop, onDeleteRoom: noop,
  }));
  assert.equal((html.match(/>Delete room</g) ?? []).length, 1);
  assert.equal((html.match(/>End room</g) ?? []).length, 1);
  assert.equal((html.match(/>Messages</g) ?? []).length, 3);                  // header + two rows
  assert.ok(html.includes(">7<"));
});

// ---- Range E NIT (Checker Range D v2): a page requested before a reconnect snapshot is dropped ---------------
test("store: a gap page requested before a reconnect snapshot cannot re-add a message after it", async () => {
  let release!: (v: unknown) => void;
  let current: () => unknown = () => snap({ messages: [msg(1)], last_seq: 1 });
  const k = kit(() => undefined, {
    messages: () => new Promise((r) => { release = r; }),
    current: () => current(),
  });
  k.store.start();
  await tick();
  k.emit("room.message", secret(3));                  // seq 2 is missing: a gap page is requested and stays in flight
  await tick();
  // the stream drops; seq 2 is deleted and 98 more messages are sent while it is down. The snapshot is 51..100
  current = () => snap({ messages: Array.from({ length: 50 }, (_, i) => msg(i + 51)), last_seq: 100 });
  k.emit("hub.hello", { client_id: "c" });
  await tick();
  assert.equal(k.store.getState().view.chat.lastSeq, 100);
  release({ items: [secret(2), secret(3)], last_seq: 3 });   // the old reply lands after the snapshot
  await tick();
  await tick();
  const c = k.store.getState().view.chat;
  assert.ok(!JSON.stringify(c).includes("secret-"), "an older message came back with its body");
  assert.equal(c.messages.find((m) => m.seq === 2), undefined);
  assert.deepEqual([c.messages[0].seq, c.messages.at(-1)?.seq, c.lastSeq], [51, 100, 100]);
});
