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

/** How many deleted-message ids a client remembers (a delete that arrives before
 * the message it names must still win when the message shows up). */
export const KEEP_TOMBSTONES = 2000;

export type ChatView = {
  roomId: string | null;
  messages: ChatMessage[];
  /** A contiguous cursor: every seq up to this one is held (or sits below the
   * newest-50 window a snapshot vouched for). A message past a hole never moves
   * it, so a gap is fetched from here and nothing in the middle is skipped. */
  lastSeq: number;
  reactions: ChatReaction[];
  /** Ids known to be deleted, kept even when the message is not in memory (a
   * delete event ahead of a stale page or send reply). A tombstone never reverts. */
  tombstones: string[];
};

export const EMPTY_CHAT: ChatView = { roomId: null, messages: [], lastSeq: 0, reactions: [], tombstones: [] };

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

const asTombstone = (m: ChatMessage): ChatMessage => ({ ...m, body: "", deleted: true });

/** Fold messages into what is held by seq. A seq already held is replaced, except a
 * tombstone never comes back, and a message whose id is a known deletion arrives as
 * a tombstone (never with its body). Returns every row (unsliced) and the ids now
 * known deleted. */
function fold(
  held: readonly ChatMessage[],
  tombstones: readonly string[],
  incoming: readonly ChatMessage[],
): { all: ChatMessage[]; tombstones: string[] } {
  const dead = new Set(tombstones);
  const bySeq = new Map<number, ChatMessage>();
  for (const m of held) bySeq.set(m.seq, dead.has(m.id) && !m.deleted ? asTombstone(m) : m);
  for (const raw of incoming) {
    let m = normalizeMessage(raw);
    if (!m) continue;
    if (m.deleted) dead.add(m.id);
    else if (dead.has(m.id)) m = asTombstone(m);
    const old = bySeq.get(m.seq);
    if (old?.deleted && !m.deleted) continue;
    bySeq.set(m.seq, m);
  }
  return {
    all: [...bySeq.values()].sort((a, b) => a.seq - b.seq),
    tombstones: [...dead].slice(-KEEP_TOMBSTONES),
  };
}

/** The cursor moved forward over every seq that is held back to back. */
function advance(all: readonly ChatMessage[], from: number): number {
  const seqs = new Set(all.map((m) => m.seq));
  let s = from;
  while (seqs.has(s + 1)) s += 1;
  return s;
}

/** Merge messages in by seq (a seq already held is replaced, unless the held one
 * is a tombstone: a delete never comes back), keep the newest KEEP_MESSAGES. */
export function mergeMessages(
  held: readonly ChatMessage[],
  incoming: readonly ChatMessage[],
  tombstones: readonly string[] = [],
): ChatMessage[] {
  return fold(held, tombstones, incoming).all.slice(-KEEP_MESSAGES);
}

function withMessages(view: ChatView, incoming: readonly ChatMessage[]): ChatView {
  const f = fold(view.messages, view.tombstones, incoming);
  // the cursor moves over the full run first, then the newest KEEP_MESSAGES are kept
  const lastSeq = advance(f.all, view.lastSeq);
  return { ...view, messages: f.all.slice(-KEEP_MESSAGES), lastSeq, tombstones: f.tombstones };
}

/** Mark one message deleted (a `room.message_deleted` event, or this client's own
 * delete). The id is remembered even when the message is not in memory. */
export function chatWithDeleted(view: ChatView, id: string): ChatView {
  const known = view.tombstones.includes(id);
  const hit = view.messages.some((m) => m.id === id && !m.deleted);
  if (known && !hit) return view;
  return {
    ...view,
    messages: hit ? view.messages.map((m) => (m.id === id ? asTombstone(m) : m)) : view.messages,
    tombstones: known ? view.tombstones : [...view.tombstones, id].slice(-KEEP_TOMBSTONES),
  };
}

/** A snapshot (join, create, `GET /{id}`, `GET /current`) carries the newest 50
 * messages with their current deleted state. For the same room it is the truth for
 * that window, and it also says nothing about older held messages, which could have
 * been deleted while the stream was down: those are dropped, not trusted. Messages
 * newer than the snapshot (an event that overtook it) are kept. */
export function chatFromSnapshot(roomId: string, chat: { messages: ChatMessage[]; last_seq: number } | undefined, prev: ChatView): ChatView {
  const same = prev.roomId === roomId;
  if (!chat) return same ? prev : { ...EMPTY_CHAT, roomId };
  const incoming = chat.messages ?? [];
  const last = Number(chat.last_seq) || 0;
  const seqs = incoming.filter((m) => m && Number.isInteger(m.seq) && m.seq >= 1).map((m) => m.seq);
  const first = seqs.length ? Math.min(...seqs) : last + 1;
  const base = same ? prev.messages.filter((m) => m.seq >= first) : [];
  const f = fold(base, same ? prev.tombstones : [], incoming);
  const lastSeq = advance(f.all, Math.max(same ? prev.lastSeq : 0, last));
  return {
    roomId,
    messages: f.all.slice(-KEEP_MESSAGES),
    lastSeq,
    reactions: same ? prev.reactions : [],
    tombstones: f.tombstones,
  };
}

export function chatWithPage(view: ChatView, roomId: string, page: { items: ChatMessage[]; last_seq: number }): ChatView {
  if (view.roomId !== roomId) return view;
  return withMessages(view, page.items ?? []);
}

export type ChatEffect = "none" | "fetch";

/** One chat event in. A message past a hole (its seq is beyond the contiguous
 * cursor + 1) is kept and the caller fetches from the cursor (`afterSeq`) until the
 * hole is closed. */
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
      const next = withMessages(view, [m]);
      return { view: next, effect: next.lastSeq < m.seq ? "fetch" : "none", afterSeq: next.lastSeq };
    }
    case "room.message_deleted": {
      if (typeof d.id !== "string") return none;
      const next = chatWithDeleted(view, d.id);
      return { view: next, effect: "none", afterSeq: view.lastSeq };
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
