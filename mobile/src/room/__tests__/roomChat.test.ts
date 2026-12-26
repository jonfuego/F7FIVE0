// Range D on the app: the chat cleaner against the server's vectors (frontend/lib/room-chat.cases.json,
// the same file the backend and web test against), the session's chat path (send checks, error labels,
// seq-gap fetch, tombstones, reactions), and the phone chat sheet and TV strip rendered for real with
// the spec 10.3 payloads in every name and body: each reaches the tree only as a Text child.
import { readFileSync } from "fs";
import { join } from "path";
import React from "react";

import { checkBody, cleanBody, REACTION_SHOW_MS, type ChatMessage, type ChatView } from "../roomChat";
import { RoomSession, type SessionClient } from "../roomSession";
import { tvChatLines } from "../roomLabels";
import { cleanName } from "../roomText";
import type { RoomSnapshot } from "../rooms";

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
function harness(send: (body: string) => Promise<ChatMessage>) {
  const calls: string[] = [];
  let now = 1000;
  const client: SessionClient = {
    clientId: "c1",
    connect: () => undefined,
    close: () => undefined,
    send: async () => snap(),
    report: async () => undefined,
    rooms: {
      current: async () => snap({ messages: [msg(1)], last_seq: 1 }),
      snapshot: async () => snap(),
      invites: async () => ({ count: 0, items: [] }),
      create: async () => snap(),
      join: async () => snap(),
      decline: async () => undefined,
      leave: async () => undefined,
      messages: async (_id, after) => (calls.push(`messages after=${after}`), { items: [msg(2), msg(3)], last_seq: 3 }),
      sendMessage: async (_id, body) => (calls.push(`send ${body}`), send(body)),
      deleteMessage: async (_id, mid) => void calls.push(`delete ${mid}`),
      react: async (_id, e) => void calls.push(`react ${e}`),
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
const view = (messages: ChatMessage[], extra: Partial<ChatView> = {}): ChatView => ({ roomId: "r1", messages, lastSeq: messages.length, reactions: [], ...extra });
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
