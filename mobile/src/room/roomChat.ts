// Watch Together chat and reactions on the app: types, the text cleaner (mirror of the
// server's services/room_chat.clean_body, same as the web's lib/room-chat.ts), and
// the pure chat reducer.
//
// The server cleans and stores every body; this is the second layer, so a body
// that reaches the screen by any path (a snapshot, an event, a page of history)
// is plain text. Components render bodies as React text nodes only, with
// `white-space: pre-wrap` for the kept newlines. Never as HTML, never as a link.

import { cleanName } from "./roomText";

export const BODY_MAX_CHARS = 500;
export const BODY_MAX_BYTES = 2000;
/** How many messages a client keeps in memory (the server keeps them all). */
export const KEEP_MESSAGES = 200;

// Same set as roomText.ts and the server.
const STRIPPED = new Set<number>([
  0x202a, 0x202b, 0x202c, 0x202d, 0x202e,
  0x2066, 0x2067, 0x2068, 0x2069,
  0x200b, 0x200c, 0x200d, 0x2060, 0x200e, 0x200f, 0x061c, 0xfeff,
]);

function isControl(cp: number): boolean {
  return cp <= 0x1f || (cp >= 0x7f && cp <= 0x9f);
}

export type BodyCheck = { ok: true; body: string } | { ok: false; code: "message_empty" | "message_too_long" };

/** NFC; CR, CRLF and Unicode line separators to LF; other controls, bidi and
 * zero-width characters removed; a run of newlines (and the blanks around it)
 * to one LF; trimmed. Then the 500 code point / 2000 byte limit. */
export function checkBody(text: unknown): BodyCheck {
  if (typeof text !== "string") return { ok: false, code: "message_empty" };
  const s = text.normalize("NFC").replace(/\r\n|[\r\u2028\u2029\u0085]/g, "\n");
  let kept = "";
  for (const ch of s) {
    const cp = ch.codePointAt(0) as number;
    if (STRIPPED.has(cp)) continue;
    if (ch !== "\n" && isControl(cp)) continue;
    kept += ch;
  }
  const out = kept.replace(/[ \t]*\n\s*/g, "\n").trim();
  if (!out) return { ok: false, code: "message_empty" };
  if (Array.from(out).length > BODY_MAX_CHARS || new TextEncoder().encode(out).length > BODY_MAX_BYTES) {
    return { ok: false, code: "message_too_long" };
  }
  return { ok: true, body: out };
}

/** The render-side clean: same rules, but an over-long body is cut rather than
 * refused (it came from the server, which already checked it). */
export function cleanBody(text: unknown): string {
  const r = checkBody(text);
  if (r.ok) return r.body;
  if (r.code === "message_empty" || typeof text !== "string") return "";
  const cut = checkBody(Array.from(text).slice(0, BODY_MAX_CHARS).join(""));
  if (cut.ok) return cut.body;
  // still over 2000 bytes: drop code points until it fits
  let s = Array.from(text.normalize("NFC")).slice(0, BODY_MAX_CHARS);
  while (s.length > 0) {
    const c = checkBody(s.join(""));
    if (c.ok) return c.body;
    s = s.slice(0, -1);
  }
  return "";
}

// ---- reactions: a fixed list of ids; the glyph is chosen here, never sent --------------------
export const REACTIONS = {
  heart: "\u2764\uFE0F",
  laugh: "\u{1F602}",
  wow: "\u{1F62E}",
  clap: "\u{1F44F}",
  fire: "\u{1F525}",
  sad: "\u{1F622}",
  thumbs_up: "\u{1F44D}",
  eyes: "\u{1F440}",
} as const;
export type ReactionId = keyof typeof REACTIONS;
export const REACTION_IDS = Object.keys(REACTIONS) as ReactionId[];

export function isReactionId(v: unknown): v is ReactionId {
  return typeof v === "string" && Object.prototype.hasOwnProperty.call(REACTIONS, v);
}

/** How long a reaction stays on screen. */
export const REACTION_SHOW_MS = 4000;

// ---- messages ---------------------------------------------------------------------------------
export type ChatMessage = {
  room_id: string;
  id: string;
  seq: number;
  user_id: string | null;
  display_name: string;
  body: string;
  created_at: string | null;
  deleted: boolean;
};

export type ChatReaction = { key: string; user_id: string; emoji_id: ReactionId; at_ms: number };

export type ChatView = {
  roomId: string | null;
  messages: ChatMessage[];
  /** The highest seq this client has seen (from a snapshot, a page or an event). */
  lastSeq: number;
  reactions: ChatReaction[];
};

export const EMPTY_CHAT: ChatView = { roomId: null, messages: [], lastSeq: 0, reactions: [] };

export function normalizeMessage(m: ChatMessage): ChatMessage | null {
  if (!m || typeof m.id !== "string" || !Number.isInteger(m.seq) || m.seq < 1) return null;
  const deleted = m.deleted === true;
  return {
    room_id: String(m.room_id ?? ""),
    id: m.id,
    seq: m.seq,
    user_id: typeof m.user_id === "string" ? m.user_id : null,
    display_name: cleanName(m.display_name),
    body: deleted ? "" : cleanBody(m.body),
    created_at: typeof m.created_at === "string" ? m.created_at : null,
    deleted,
  };
}

/** Merge messages in by seq (a seq already held is replaced, unless the held one
 * is a tombstone: a delete never comes back), keep the newest KEEP_MESSAGES. */
export function mergeMessages(held: readonly ChatMessage[], incoming: readonly ChatMessage[]): ChatMessage[] {
  const bySeq = new Map<number, ChatMessage>();
  for (const m of held) bySeq.set(m.seq, m);
  for (const raw of incoming) {
    const m = normalizeMessage(raw);
    if (!m) continue;
    const old = bySeq.get(m.seq);
    if (old?.deleted && !m.deleted) continue;
    bySeq.set(m.seq, m);
  }
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq).slice(-KEEP_MESSAGES);
}

export function chatFromSnapshot(roomId: string, chat: { messages: ChatMessage[]; last_seq: number } | undefined, prev: ChatView): ChatView {
  const same = prev.roomId === roomId;
  if (!chat) return same ? prev : { ...EMPTY_CHAT, roomId };
  const base = same ? prev.messages : [];
  return {
    roomId,
    messages: mergeMessages(base, chat.messages ?? []),
    lastSeq: Math.max(same ? prev.lastSeq : 0, Number(chat.last_seq) || 0),
    reactions: same ? prev.reactions : [],
  };
}

export function chatWithPage(view: ChatView, roomId: string, page: { items: ChatMessage[]; last_seq: number }): ChatView {
  if (view.roomId !== roomId) return view;
  const messages = mergeMessages(view.messages, page.items ?? []);
  const top = messages.length ? messages[messages.length - 1].seq : 0;
  return { ...view, messages, lastSeq: Math.max(view.lastSeq, top, Number(page.last_seq) || 0) };
}

export type ChatEffect = "none" | "fetch";

/** One chat event in. A message whose seq skips past lastSeq + 1 means this
 * client missed something (a reconnect): it is kept and the caller fetches the
 * gap (`after_seq` = the lastSeq before the event). */
export function reduceChatEvent(
  view: ChatView,
  ev: { type: string; data: unknown },
  nowMs: number,
): { view: ChatView; effect: ChatEffect; afterSeq: number } {
  const d = (ev.data ?? {}) as Record<string, unknown>;
  const none = { view, effect: "none" as ChatEffect, afterSeq: view.lastSeq };
  if (!view.roomId || d.room_id !== view.roomId) return none;
  switch (ev.type) {
    case "room.message": {
      const m = normalizeMessage(d as unknown as ChatMessage);
      if (!m) return none;
      const gap = m.seq > view.lastSeq + 1;
      return {
        view: { ...view, messages: mergeMessages(view.messages, [m]), lastSeq: Math.max(view.lastSeq, m.seq) },
        effect: gap ? "fetch" : "none",
        afterSeq: view.lastSeq,
      };
    }
    case "room.message_deleted": {
      const id = d.id;
      const messages = view.messages.map((m) => (m.id === id ? { ...m, body: "", deleted: true } : m));
      return { view: { ...view, messages }, effect: "none", afterSeq: view.lastSeq };
    }
    case "room.reaction": {
      if (!isReactionId(d.emoji_id) || typeof d.user_id !== "string") return none;
      const live = view.reactions.filter((r) => nowMs - r.at_ms < REACTION_SHOW_MS);
      const r: ChatReaction = { key: `${d.user_id}:${nowMs}:${live.length}`, user_id: d.user_id, emoji_id: d.emoji_id, at_ms: nowMs };
      return { view: { ...view, reactions: [...live, r].slice(-20) }, effect: "none", afterSeq: view.lastSeq };
    }
    default:
      return none;
  }
}

export function pruneReactions(view: ChatView, nowMs: number): ChatView {
  const live = view.reactions.filter((r) => nowMs - r.at_ms < REACTION_SHOW_MS);
  return live.length === view.reactions.length ? view : { ...view, reactions: live };
}

/** Short labels for the chat errors a person can hit. */
export function chatErrorLabel(detail: string | null | undefined, status?: number): string {
  switch (detail) {
    case "message_empty":
      return "Type a message";
    case "message_too_long":
      return "Message is too long";
    case "chat_full":
      return "Chat is full";
    case "not_sender":
      return "You cannot do that";
    default:
      if (status === 429) return "Too fast, wait a moment";
      return "Could not send";
  }
}
