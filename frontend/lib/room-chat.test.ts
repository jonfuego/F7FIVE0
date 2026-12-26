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
  roomId: "r1", messages, lastSeq, reactions: [],
});

test("a message in order is appended with no fetch; a gap asks for the missing seqs", () => {
  let out = reduceChatEvent(chat([msg(1), msg(2)]), { type: "room.message", data: msg(3) }, 0);
  assert.deepEqual(out.view.messages.map((m) => m.seq), [1, 2, 3]);
  assert.equal(out.effect, "none");
  out = reduceChatEvent(out.view, { type: "room.message", data: msg(7) }, 0);
  assert.equal(out.effect, "fetch");
  assert.equal(out.afterSeq, 3);
  assert.equal(out.view.lastSeq, 7);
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
function kit(post: (path: string, body?: unknown) => unknown) {
  const calls: { method: string; path: string; body?: unknown }[] = [];
  const http: Http = {
    get: async <T,>(path: string) => {
      calls.push({ method: "GET", path });
      if (path === "/api/rooms/current") return snap({ messages: [msg(1)], last_seq: 1 }) as T;
      if (path.startsWith("/api/rooms/r1/messages")) return { items: [msg(2), msg(3)], last_seq: 3 } as T;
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
