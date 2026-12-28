// Range D on the app: the chat cleaner against the server's vectors (frontend/lib/room-chat.cases.json,
// the same file the backend and web test against), the session's chat path (send checks, error labels,
// seq-gap fetch, tombstones, reactions), and the phone chat sheet and TV strip rendered for real with
// the spec 10.3 payloads in every name and body: each reaches the tree only as a Text child.
import { readFileSync } from "fs";
import { join } from "path";
import React from "react";

import { chatFromSnapshot, chatWithPage, checkBody, cleanBody, EMPTY_CHAT, KEEP_MESSAGES, reduceChatEvent, REACTION_SHOW_MS, type ChatMessage, type ChatView } from "../roomChat";
import { RoomSession, type SessionClient } from "../roomSession";
import { tvChatLines } from "../roomLabels";
import { cleanName } from "../roomText";
import { EMPTY_VIEW, reduceEvent, withSnapshot, type ChatPage, type RoomSnapshot } from "../rooms";

jest.mock("react-native", () => ({
  Pressable: "Pressable",
  ScrollView: "ScrollView",
  Text: "Text",
  TextInput: "TextInput",
  View: "View",
  StyleSheet: { create: <T,>(s: T) => s, hairlineWidth: 1 },
  Platform: { isTV: false, OS: "android" },
}));
jest.mock("@/tv/TVPressable", () => ({ TVPressable: "TVPressable" }));
jest.mock("@/state/theme", () => ({
  colors: new Proxy({}, { get: () => "#000" }),
  fonts: new Proxy({}, { get: () => "font" }),
  radius: { sm: 4, md: 8, lg: 8, pill: 999 },
  spacing: { xs: 2, sm: 4, md: 8, lg: 12, xl: 16, xxl: 24 },
  typography: { body: {}, label: {}, caption: {} },
  MIN_TOUCH: 44,
}));

// eslint-disable-next-line @typescript-eslint/no-require-imports
const TestRenderer = require("react-test-renderer");
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
beforeAll(() => {
  jest.spyOn(console, "error").mockImplementation(() => undefined);
});
/* eslint-disable @typescript-eslint/no-require-imports */
const { RoomChatSheet } = require("../RoomChatSheet");
const { TVRoomChatStrip } = require("../TVRoomChatStrip");
/* eslint-enable @typescript-eslint/no-require-imports */

const CASES: ({ in: string; out: string } | { in: string; error: string })[] = JSON.parse(
  readFileSync(join(__dirname, "..", "..", "..", "..", "frontend", "lib", "room-chat.cases.json"), "utf8"),
);

describe("cleaner", () => {
  it("matches every server vector", () => {
    expect(CASES.length).toBeGreaterThanOrEqual(25);
    for (const c of CASES) {
      if ("error" in c) expect(checkBody(c.in)).toEqual({ ok: false, code: c.error });
      else expect(checkBody(c.in)).toEqual({ ok: true, body: c.out });
    }
  });
  it("render-side clean cuts instead of refusing", () => {
    expect(Array.from(cleanBody("x".repeat(900)))).toHaveLength(500);
    expect(cleanBody(undefined)).toBe("");
  });
});

// ---- session ------------------------------------------------------------------------------------
const msg = (seq: number, over: Partial<ChatMessage> = {}): ChatMessage => ({
  room_id: "r1", id: `m${seq}`, seq, user_id: "u1", display_name: "Ann", body: `b${seq}`, created_at: null, deleted: false, ...over,
});
function snap(chat?: RoomSnapshot["chat"]): RoomSnapshot {
  return {
    room: { id: "r1", host_user_id: "u1", media_file_id: "m1", media_kind: "movie", title: "T", state: "open", everyone_controls: false, max_members: 8 },
    state: { room_id: "r1", rev: 1, playing: false, anchor_pos_ms: 0, anchor_server_ms: 0, media_file_id: "m1", hold: null, cmd: null, by_user_id: null, server_ms: 0 },
    members: [],
    me: { user_id: "u2", is_host: false, has_control: false },
    ...(chat ? { chat } : {}),
  };
}
function harness(
  send: (body: string) => Promise<ChatMessage>,
  opts: { messages?: (after: number, limit: number) => ChatPage | Promise<ChatPage>; current?: () => RoomSnapshot } = {},
) {
  const calls: string[] = [];
  let now = 1000;
  const client: SessionClient = {
    clientId: "c1",
    connect: () => undefined,
    close: () => undefined,
    send: async () => snap(),
    report: async () => undefined,
    rooms: {
      current: async () => (opts.current ? opts.current() : snap({ messages: [msg(1)], last_seq: 1 })),
      snapshot: async () => (opts.current ? opts.current() : snap()),
      invites: async () => ({ count: 0, items: [] }),
      create: async () => snap(),
      join: async () => snap(),
      decline: async () => undefined,
      leave: async () => undefined,
      messages: async (_id, after, limit) => (
        calls.push(`messages after=${after}`),
        opts.messages ? opts.messages(after ?? 0, limit ?? 50) : { items: [msg(2), msg(3)], last_seq: 3 }
      ),
      sendMessage: async (_id, body) => (calls.push(`send ${body}`), send(body)),
      deleteMessage: async (_id, mid) => void calls.push(`delete ${mid}`),
      react: async (_id, e) => void calls.push(`react ${e}`),
      queueAdd: async () => ({ queue: [], queue_rev: 0, next_media_file_id: null, handover_at_ms: null }),
      queueRemove: async () => ({ queue: [], queue_rev: 0, next_media_file_id: null, handover_at_ms: null }),
      queueMove: async () => ({ queue: [], queue_rev: 0, next_media_file_id: null, handover_at_ms: null }),
    },
  };
  const s = new RoomSession({ client, setTimeout: () => 0, clearTimeout: () => undefined, now: () => now });
  return { s, calls, tick: (ms: number) => (now += ms) };
}
const flush = () => new Promise((r) => setImmediate(r));

describe("session chat", () => {
  it("an empty or too-long message never leaves the app; a good one is cleaned and added", async () => {
    const h = harness(async () => msg(2, { user_id: "u2", body: "hi" }));
    h.s.start();
    await flush();
    expect(await h.s.sendMessage(" \u200b ")).toBe(false);
    expect(h.s.state.chatError).toBe("Type a message");
    expect(await h.s.sendMessage("y".repeat(501))).toBe(false);
    expect(h.s.state.chatError).toBe("Message is too long");
    expect(h.calls).toEqual([]);
    expect(await h.s.sendMessage(" hi\u202e ")).toBe(true);
    expect(h.calls).toEqual(["send hi"]);
    expect(h.s.state.view.chat.messages.map((m) => m.seq)).toEqual([1, 2]);
    expect(h.s.state.chatError).toBeNull();
  });

  it("chat_full and a 429 get their labels", async () => {
    let n = 0;
    const h = harness(async () => {
      n++;
      throw n === 1 ? Object.assign(new Error("x"), { status: 409, body: { detail: "chat_full" } }) : Object.assign(new Error("x"), { status: 429 });
    });
    h.s.start();
    await flush();
    await h.s.sendMessage("x");
    expect(h.s.state.chatError).toBe("Chat is full");
    await h.s.sendMessage("x");
    expect(h.s.state.chatError).toBe("Too fast, wait a moment");
  });

  it("a seq gap fetches after the last seen seq; a tombstone fans in; reactions expire", async () => {
    const h = harness(async () => msg(9));
    h.s.start();
    await flush();
    h.s.handleEvent({ type: "room.message", data: msg(3) });
    await flush();
    expect(h.calls).toContain("messages after=1");
    expect(h.s.state.view.chat.messages.map((m) => m.seq)).toEqual([1, 2, 3]);
    h.s.handleEvent({ type: "room.message_deleted", data: { room_id: "r1", id: "m2", seq: 2 } });
    expect(h.s.state.view.chat.messages[1]).toMatchObject({ deleted: true, body: "" });
    h.s.handleEvent({ type: "room.reaction", data: { room_id: "r1", user_id: "u1", emoji_id: "fire" } });
    h.s.handleEvent({ type: "room.reaction", data: { room_id: "r1", user_id: "u1", emoji_id: "<b>" } });
    h.s.handleEvent({ type: "room.reaction", data: { room_id: "other", user_id: "u1", emoji_id: "fire" } });
    expect(h.s.state.view.chat.reactions.map((r) => r.emoji_id)).toEqual(["fire"]);
    h.tick(REACTION_SHOW_MS);
    h.s.pruneReactions();
    expect(h.s.state.view.chat.reactions).toEqual([]);
    await h.s.deleteMessage("m1");
    await h.s.react("heart");
    expect(h.calls).toEqual(expect.arrayContaining(["delete m1", "react heart"]));
  });
});

// ---- Fix round 1: tombstones survive out-of-order responses and reconnects; gaps drain -----------------
const secret = (seq: number) => msg(seq, { body: `secret-${seq}` });
const serverRows = (n: number) => Array.from({ length: n }, (_, i) => msg(i + 1));
const pageOf = (rows: () => ChatMessage[]) => (after: number, limit: number): ChatPage => {
  const all = rows();
  return { items: all.filter((m) => m.seq > after).slice(0, limit), last_seq: all.length };
};

describe("tombstones", () => {
  it("a delete that arrives before a stale page is not undone by the page", () => {
    let v = chatFromSnapshot("r1", { messages: [msg(1)], last_seq: 1 }, EMPTY_CHAT);
    v = reduceChatEvent(v, { type: "room.message_deleted", data: { room_id: "r1", id: "m2", seq: 2 } }, 0).view;
    v = chatWithPage(v, "r1", { items: [secret(2)], last_seq: 2 });
    expect(v.messages.find((m) => m.seq === 2)).toMatchObject({ deleted: true, body: "" });
    expect(JSON.stringify(v)).not.toContain("secret-2");
  });

  it("a delete that arrives before the message event is not undone by it either", () => {
    let v = view([msg(1)]);
    v = reduceChatEvent(v, { type: "room.message_deleted", data: { room_id: "r1", id: "m2", seq: 2 } }, 0).view;
    v = reduceChatEvent(v, { type: "room.message", data: secret(2) }, 0).view;
    expect(v.messages[1]).toMatchObject({ deleted: true, body: "" });
    expect(JSON.stringify(v)).not.toContain("secret-2");
  });

  it("session: a delete event that lands before the send reply wins over the reply", async () => {
    let release!: (m: ChatMessage) => void;
    const h = harness(() => new Promise<ChatMessage>((r) => { release = r; }));
    h.s.start();
    await flush();
    const sent = h.s.sendMessage("secret-2");
    await flush();
    h.s.handleEvent({ type: "room.message_deleted", data: { room_id: "r1", id: "m2", seq: 2 } });
    release(secret(2));
    expect(await sent).toBe(true);
    expect(h.s.state.view.chat.messages.find((m) => m.seq === 2)).toMatchObject({ deleted: true, body: "" });
    expect(JSON.stringify(h.s.state.view.chat)).not.toContain("secret-2");
  });

  it("session: a delete event that lands before a gap page wins over the page", async () => {
    const h = harness(async () => msg(9), { messages: () => ({ items: [secret(2), secret(3)], last_seq: 3 }) });
    h.s.start();
    await flush();
    h.s.handleEvent({ type: "room.message_deleted", data: { room_id: "r1", id: "m2", seq: 2 } });
    h.s.handleEvent({ type: "room.message", data: secret(3) });
    await flush();
    const held = h.s.state.view.chat.messages;
    expect(held.map((m) => [m.seq, m.deleted])).toEqual([[1, false], [2, true], [3, false]]);
    expect(held[1].body).toBe("");
  });

  it("a reconnect snapshot of the newest 50 does not keep an older message that was deleted meanwhile", () => {
    let v = chatFromSnapshot("r1", { messages: Array.from({ length: 50 }, (_, i) => secret(i + 1)), last_seq: 50 }, EMPTY_CHAT);
    v = chatFromSnapshot("r1", { messages: Array.from({ length: 50 }, (_, i) => secret(i + 51)), last_seq: 100 }, v);
    expect(v.messages.find((m) => m.seq === 1)).toBeUndefined();
    expect(JSON.stringify(v.messages.filter((m) => m.seq < 51))).not.toContain("secret-");
    expect([v.messages[0].seq, v.messages[v.messages.length - 1].seq, v.lastSeq]).toEqual([51, 100, 100]);
  });

  it("a reconnect snapshot is the truth inside its window, and keeps a newer event that overtook it", () => {
    let v = chatFromSnapshot("r1", { messages: Array.from({ length: 60 }, (_, i) => secret(i + 1)), last_seq: 60 }, EMPTY_CHAT);
    v = reduceChatEvent(v, { type: "room.message", data: secret(61) }, 0).view;
    const win = Array.from({ length: 50 }, (_, i) => (i + 11 === 55 ? msg(55, { deleted: true, body: "" }) : secret(i + 11)));
    v = chatFromSnapshot("r1", { messages: win, last_seq: 60 }, v);
    expect(v.messages.find((m) => m.seq === 55)).toMatchObject({ deleted: true, body: "" });
    expect(v.messages.find((m) => m.seq === 10)).toBeUndefined();
    expect(v.messages.find((m) => m.seq === 61)?.body).toBe("secret-61");
    expect(v.lastSeq).toBe(61);
  });

  it("withSnapshot keeps tombstones across a reconnect snapshot of the same room", () => {
    let v = withSnapshot(EMPTY_VIEW, snap({ messages: [msg(1), msg(2)], last_seq: 2 }));
    v = reduceEvent(v, { type: "room.message_deleted", data: { room_id: "r1", id: "m2", seq: 2 } }, 0).view;
    v = withSnapshot(v, snap({ messages: [msg(1), secret(2)], last_seq: 2 }));
    expect(v.chat.messages[1]).toMatchObject({ deleted: true, body: "" });
  });
});

describe("gap recovery past one page", () => {
  it("a message past a hole keeps the cursor below the hole", () => {
    const out = reduceChatEvent(view([msg(1), msg(2), msg(3)]), { type: "room.message", data: msg(7) }, 0);
    expect([out.effect, out.afterSeq, out.view.lastSeq]).toEqual(["fetch", 3, 3]);
    expect(out.view.messages.map((m) => m.seq)).toEqual([1, 2, 3, 7]);
  });

  it("a gap of 249 messages is drained page by page, nothing in the middle is lost", async () => {
    const h = harness(async () => msg(9), { messages: pageOf(() => serverRows(250)) });
    h.s.start();
    await flush();
    h.s.handleEvent({ type: "room.message", data: msg(250) });
    await flush();
    await flush();
    expect(h.calls.filter((c) => c.startsWith("messages"))).toEqual(["messages after=1", "messages after=101", "messages after=201"]);
    const c = h.s.state.view.chat;
    expect(c.messages.map((m) => m.seq)).toEqual(Array.from({ length: KEEP_MESSAGES }, (_, i) => 51 + i));
    expect(c.lastSeq).toBe(250);
  });

  it("a page that fails mid-gap leaves the cursor at the last contiguous seq, and the next event resumes there", async () => {
    let n = 0;
    let rows = 250;
    const page = pageOf(() => serverRows(rows));
    const h = harness(async () => msg(9), {
      messages: (a, l) => {
        if (++n === 2) throw new Error("down");
        return page(a, l);
      },
    });
    h.s.start();
    await flush();
    h.s.handleEvent({ type: "room.message", data: msg(250) });
    await flush();
    await flush();
    expect(h.s.state.view.chat.lastSeq).toBe(101);
    rows = 251;
    h.s.handleEvent({ type: "room.message", data: msg(251) });
    await flush();
    await flush();
    expect(h.calls.filter((c) => c.startsWith("messages"))[2]).toBe("messages after=101");
    const c = h.s.state.view.chat;
    expect(c.lastSeq).toBe(251);
    const seqs = c.messages.map((m) => m.seq);
    expect(seqs).toEqual(Array.from({ length: seqs.length }, (_, i) => seqs[0] + i));
  });

  it("our own send reply past a hole fetches the hole instead of skipping it", async () => {
    const h = harness(async () => msg(40), { messages: pageOf(() => serverRows(40)) });
    h.s.start();
    await flush();
    expect(await h.s.sendMessage("hello")).toBe(true);
    await flush();
    expect(h.calls).toContain("messages after=1");
    const c = h.s.state.view.chat;
    expect(c.messages.map((m) => m.seq)).toEqual(Array.from({ length: 40 }, (_, i) => i + 1));
    expect(c.lastSeq).toBe(40);
  });

  // Range E NIT (Checker Range D v2): a page requested before a reconnect snapshot is dropped.
  it("a gap page requested before a reconnect snapshot cannot re-add a message after it", async () => {
    let release!: (p: ChatPage) => void;
    let current = () => snap({ messages: [msg(1)], last_seq: 1 });
    const h = harness(async () => msg(9), {
      messages: () => new Promise<ChatPage>((r) => { release = r; }),
      current: () => current(),
    });
    h.s.start();
    await flush();
    h.s.handleEvent({ type: "room.message", data: secret(3) });      // seq 2 missing: a gap page is in flight
    await flush();
    // the stream dropped; seq 2 was deleted and 98 more sent meanwhile. The snapshot is 51..100
    current = () => snap({ messages: Array.from({ length: 50 }, (_, i) => msg(i + 51)), last_seq: 100 });
    h.s.handleEvent({ type: "hub.hello", data: { client_id: "c1" } });
    await flush();
    await flush();
    expect(h.s.state.view.chat.lastSeq).toBe(100);
    release({ items: [secret(2), secret(3)], last_seq: 3 });         // the old reply lands after the snapshot
    await flush();
    await flush();
    const c = h.s.state.view.chat;
    expect(JSON.stringify(c)).not.toContain("secret-");
    expect(c.messages.find((m) => m.seq === 2)).toBeUndefined();
    expect([c.messages[0].seq, c.messages[c.messages.length - 1].seq, c.lastSeq]).toEqual([51, 100, 100]);
  });
});

// ---- render ------------------------------------------------------------------------------------
const PAYLOADS = ["<img src=x onerror=alert(1)>", "<script>alert(1)</script>", "javascript:alert(1)", "\"'><svg onload=1>"];
const HOSTS = new Set(["View", "Text", "Pressable", "ScrollView", "TVPressable", "TextInput"]);
const FORBIDDEN_PROPS = ["dangerouslySetInnerHTML", "source", "href", "html", "uri"];
type Node = { type: string; props: Record<string, unknown>; children: (Node | string)[] | null };
function render(el: React.ReactElement): Node {
  let r: { toJSON(): Node } | undefined;
  TestRenderer.act(() => {
    r = TestRenderer.create(el);
  });
  return r!.toJSON();
}
function texts(n: Node, out: { parent: string; text: string }[] = []) {
  for (const c of n.children ?? []) {
    if (typeof c === "string") out.push({ parent: n.type, text: c });
    else texts(c, out);
  }
  return out;
}
function walk(n: Node, fn: (n: Node) => void): void {
  fn(n);
  for (const c of n.children ?? []) if (typeof c !== "string") walk(c, fn);
}
function assertPlain(tree: Node, payload: string): void {
  const all = texts(tree);
  expect(all.some((t) => t.text.includes(cleanName(payload)))).toBe(true);
  for (const t of all) expect(t.parent).toBe("Text");
  walk(tree, (n) => {
    expect(HOSTS.has(n.type)).toBe(true);
    for (const k of FORBIDDEN_PROPS) expect(n.props[k]).toBeUndefined();
    for (const [k, v] of Object.entries(n.props)) {
      if (k === "accessibilityLabel" || typeof v !== "string") continue;
      expect(v.includes(payload)).toBe(false);
    }
  });
}
const view = (messages: ChatMessage[], extra: Partial<ChatView> = {}): ChatView => ({ roomId: "r1", messages, lastSeq: messages.length, reactions: [], tombstones: [], ...extra }) as ChatView;
const noop = () => undefined;

describe.each(PAYLOADS)("payload %s", (p) => {
  it("phone chat sheet: name and body are Text children", () => {
    const v = view([msg(1, { body: p, display_name: p }), msg(2, { user_id: "me", body: "mine\nnext" })], {
      reactions: [{ key: "k", user_id: "u1", emoji_id: "fire", at_ms: 0 }],
    });
    const tree = render(React.createElement(RoomChatSheet, { chat: v, me: "me", error: null, onSend: async () => true, onDelete: noop, onReact: noop, onClose: noop }));
    assertPlain(tree, p);
    expect(texts(tree).map((t) => t.text)).toContain("mine\nnext");
    expect(texts(tree).filter((t) => t.text === "Delete")).toHaveLength(1);
  });

  it("TV strip: read-only, last 3, name and body are Text children, sender of a reaction too", () => {
    const v = view([msg(1), msg(2), msg(3, { body: p }), msg(4, { display_name: p, deleted: true, body: "" })], {
      reactions: [{ key: "k", user_id: "u9", emoji_id: "heart", at_ms: 0 }],
    });
    const tree = render(React.createElement(TVRoomChatStrip, { chat: v, names: new Map([["u9", p]]), onReact: noop }));
    assertPlain(tree, p);
    const all = texts(tree).map((t) => t.text);
    expect(all).not.toContain("b1");
    expect(all).toContain("Message deleted");
    let inputs = 0;
    let buttons = 0;
    walk(tree, (n) => {
      if (n.type === "TextInput") inputs++;
      if (n.type === "TVPressable") buttons++;
    });
    expect(inputs).toBe(0);
    expect(buttons).toBe(8);
  });
});

describe("wiring", () => {
  const read = (rel: string) => readFileSync(join(__dirname, "..", "..", "..", rel), "utf8");
  it("the player shows the phone sheet and the TV strip only in a room, and the TV strip has no typing", () => {
    const src = read("src/video/VideoPlayer.tsx").replace(/\s+/g, " ");
    expect(src).toContain("{inRoom && room.snapshot && IS_TV && controlsVisible && roomCtx.actions ? (");
    expect(src).toContain("<TVRoomChatStrip");
    expect(src).toContain("{!IS_TV && inRoom && room.snapshot && roomCtx.actions ? ( <Modal visible={chatOpen}");
    expect(read("src/room/TVRoomChatStrip.tsx")).not.toContain("TextInput");
  });
  it("tvChatLines keeps the newest 3", () => {
    expect(tvChatLines({ messages: [msg(1), msg(2), msg(3), msg(4)] }).map((m) => m.seq)).toEqual([2, 3, 4]);
  });
  it("no room chat file uses an HTML or web-view API", () => {
    for (const f of ["roomChat.ts", "RoomChatSheet.tsx", "TVRoomChatStrip.tsx", "roomLabels.ts"]) {
      const src = read(`src/room/${f}`);
      for (const bad of ["dangerouslySetInnerHTML", "innerHTML", "WebView", "Linking", "insertAdjacentHTML"]) expect(src).not.toContain(bad);
    }
  });
});
