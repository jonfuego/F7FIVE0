// Watch Together: types, the HTTP client, and the pure event reducer.
//
// Everything a room shows about other people (display names, titles) is cleaned
// on the way in (`normalizeSnapshot`, `normalizeInvite`) with the mirror of the
// server's clean_label, and components clean again on render: a name or title
// reaches the screen as plain text no matter which path brought it.

import { cleanName, cleanTitle } from "./room-text.ts";
import { revAction } from "./room-sync.ts";
import {
  chatFromSnapshot,
  EMPTY_CHAT,
  reduceChatEvent,
  type ChatMessage,
  type ChatView,
  type ReactionId,
} from "./room-chat.ts";

export type SyncLabel = "ready" | "buffering" | "catching_up" | "behind" | "away";
export type Presence = "here" | "away";

export type RoomMember = {
  id: string;
  display_name: string;
  role: "host" | "member";
  can_control: boolean;
  has_control: boolean;
  presence: Presence;
  sync: SyncLabel;
};

export type RoomHold = { reason: string; since_ms: number } | null;

export type RoomStateData = {
  room_id: string;
  rev: number;
  playing: boolean;
  anchor_pos_ms: number;
  anchor_server_ms: number;
  media_file_id: string | null;
  hold: RoomHold;
  cmd: string | null;
  by_user_id: string | null;
  server_ms: number;
  /** Music rooms (Range E): the next playable queue item and the server time at which the
   * room moves to it (null while paused, held or with nothing queued). */
  next_media_file_id?: string | null;
  handover_at_ms?: number | null;
};

/** One entry of a music room's queue. The playing track is an item too (`current`). */
export type QueueItem = {
  id: string;
  media_file_id: string | null;
  title: string;
  duration_ms: number;
  added_by: string | null;
  current: boolean;
  /** An item in a library hidden from this member: the title reads "Hidden song" and there is
   * no file id and no duration. */
  hidden?: boolean;
};

/** What the queue routes answer and the `room.queue` event carries. */
export type QueueData = {
  queue: QueueItem[];
  queue_rev: number;
  next_media_file_id: string | null;
  handover_at_ms: number | null;
};

export type RoomInfo = {
  id: string;
  host_user_id: string;
  media_file_id: string | null;
  media_kind: string;
  title: string;
  state: "open" | "ended";
  everyone_controls: boolean;
  max_members: number;
};

export type RoomSnapshot = {
  room: RoomInfo;
  state: RoomStateData;
  members: RoomMember[];
  me: { user_id: string; is_host: boolean; has_control: boolean };
  /** Music rooms: the queue and its revision (empty and 0 in a video room). */
  queue?: QueueItem[];
  queue_rev?: number;
  /** Reads, create and join carry the last 50 messages; command replies do not. */
  chat?: { messages: ChatMessage[]; last_seq: number };
};

export type ChatPage = { items: ChatMessage[]; last_seq: number };

/** Every retained message of a room, oldest first, read page by page until the
 * server has no more (admin moderation, A6: nothing is purged, tombstones count as
 * rows, so no fixed page count is enough). The cursor is the highest seq received;
 * a page that does not move it ends the load, so a misbehaving server cannot loop it. */
export async function fetchAllMessages(getPage: (afterSeq: number) => Promise<ChatPage>): Promise<ChatMessage[]> {
  const out: ChatMessage[] = [];
  let after = 0;
  for (;;) {
    const page = await getPage(after);
    const fresh = (page.items ?? []).filter((m) => m.seq > after);
    if (fresh.length === 0) break;
    out.push(...fresh);
    after = Math.max(...fresh.map((m) => m.seq));
    if ((page.items ?? []).length < 100) break;
  }
  return out;
}

export type RoomInvite = {
  room_id: string;
  host: { id: string; display_name: string };
  title: string;
  media_kind: string;
};

export type Person = { id: string; display_name: string };

export type CommandType = "play" | "pause" | "seek" | "next";

export type SyncReport = {
  client_id: string;
  state: "ready" | "buffering" | "catching_up";
  has_player: boolean;
  pos_ms: number;
  rev: number;
};

// ---- normalising what the server sends --------------------------------------------------

export function normalizeMember(m: RoomMember): RoomMember {
  return { ...m, display_name: cleanName(m.display_name) };
}

export function normalizeQueueItem(i: QueueItem): QueueItem {
  return { ...i, title: cleanTitle(i.title) };
}

export function normalizeSnapshot(s: RoomSnapshot): RoomSnapshot {
  return {
    ...s,
    room: { ...s.room, title: cleanTitle(s.room.title) },
    members: s.members.map(normalizeMember),
    queue: (s.queue ?? []).map(normalizeQueueItem),
    queue_rev: s.queue_rev ?? 0,
  };
}

export function normalizeQueueData(q: QueueData): QueueData {
  return { ...q, queue: (q.queue ?? []).map(normalizeQueueItem) };
}

export function normalizeInvite(i: RoomInvite): RoomInvite {
  return {
    ...i,
    host: { ...i.host, display_name: cleanName(i.host?.display_name) },
    title: cleanTitle(i.title),
  };
}

// ---- the HTTP client (injectable, so node:test can drive it) ---------------------------------

export type Http = {
  get<T>(path: string): Promise<T>;
  post<T>(path: string, body?: unknown): Promise<T>;
  patch<T>(path: string, body?: unknown): Promise<T>;
  del<T>(path: string): Promise<T>;
};

export function createRoomsApi(http: Http) {
  const r = (id: string) => `/api/rooms/${encodeURIComponent(id)}`;
  return {
    async people(mediaFileId: string): Promise<Person[]> {
      const out = await http.get<Person[]>(`/api/rooms/people?media_file_id=${encodeURIComponent(mediaFileId)}`);
      return out.map((p) => ({ ...p, display_name: cleanName(p.display_name) }));
    },
    async create(mediaFileId: string, opts: { startSec?: number; inviteUserIds?: string[] } = {}) {
      const body: Record<string, unknown> = { media_file_id: mediaFileId };
      if (opts.startSec !== undefined) body.start_sec = opts.startSec;
      if (opts.inviteUserIds?.length) body.invite_user_ids = opts.inviteUserIds;
      return normalizeSnapshot(await http.post<RoomSnapshot>("/api/rooms", body));
    },
    async current(): Promise<RoomSnapshot | null> {
      const out = await http.get<RoomSnapshot | { room: null }>("/api/rooms/current");
      return out.room === null ? null : normalizeSnapshot(out as RoomSnapshot);
    },
    async invites(): Promise<{ count: number; items: RoomInvite[] }> {
      const out = await http.get<{ count: number; items: RoomInvite[] }>("/api/rooms/invites");
      return { count: out.count, items: out.items.map(normalizeInvite) };
    },
    async snapshot(id: string) {
      return normalizeSnapshot(await http.get<RoomSnapshot>(r(id)));
    },
    async invite(id: string, userIds: string[]) {
      return http.post<{ invited: string[]; skipped: string[] }>(`${r(id)}/invites`, { user_ids: userIds });
    },
    async join(id: string) {
      return normalizeSnapshot(await http.post<RoomSnapshot>(`${r(id)}/join`));
    },
    async decline(id: string) {
      await http.post<void>(`${r(id)}/decline`);
    },
    async leave(id: string) {
      await http.post<void>(`${r(id)}/leave`);
    },
    async end(id: string) {
      await http.post<void>(`${r(id)}/end`);
    },
    async setEveryoneControls(id: string, value: boolean) {
      return normalizeSnapshot(await http.patch<RoomSnapshot>(r(id), { everyone_controls: value }));
    },
    async makeHost(id: string, userId: string) {
      return normalizeSnapshot(await http.patch<RoomSnapshot>(r(id), { host_user_id: userId }));
    },
    async setControl(id: string, userId: string, canControl: boolean) {
      return normalizeSnapshot(
        await http.patch<RoomSnapshot>(`${r(id)}/members/${encodeURIComponent(userId)}`, { can_control: canControl }),
      );
    },
    async remove(id: string, userId: string) {
      return normalizeSnapshot(await http.post<RoomSnapshot>(`${r(id)}/members/${encodeURIComponent(userId)}/remove`));
    },
    async command(id: string, type: CommandType, posMs?: number) {
      const body: Record<string, unknown> = { cmd_id: newCmdId(), type };
      if (type === "seek" && posMs !== undefined) body.pos_ms = Math.round(posMs);
      return normalizeSnapshot(await http.post<RoomSnapshot>(`${r(id)}/commands`, body));
    },
    /** Music rooms: add tracks (at most 50 a call), remove or move an item. Controllers only. */
    async queueAdd(id: string, mediaFileIds: string[]): Promise<QueueData> {
      return normalizeQueueData(await http.post<QueueData>(`${r(id)}/queue`, { media_file_ids: mediaFileIds }));
    },
    async queueRemove(id: string, itemId: string): Promise<QueueData> {
      return normalizeQueueData(await http.del<QueueData>(`${r(id)}/queue/${encodeURIComponent(itemId)}`));
    },
    async queueMove(id: string, itemId: string, toIndex: number): Promise<QueueData> {
      return normalizeQueueData(
        await http.patch<QueueData>(`${r(id)}/queue/${encodeURIComponent(itemId)}`, { to_index: Math.max(0, Math.floor(toIndex)) }),
      );
    },
    async sync(id: string, report: SyncReport) {
      await http.post<unknown>(`${r(id)}/sync`, report);
    },
    async messages(id: string, afterSeq = 0, limit = 50): Promise<ChatPage> {
      return http.get<ChatPage>(`${r(id)}/messages?after_seq=${Math.max(0, Math.floor(afterSeq))}&limit=${limit}`);
    },
    async sendMessage(id: string, body: string): Promise<ChatMessage> {
      return http.post<ChatMessage>(`${r(id)}/messages`, { body });
    },
    async deleteMessage(id: string, messageId: string) {
      await http.del<void>(`${r(id)}/messages/${encodeURIComponent(messageId)}`);
    },
    async react(id: string, emojiId: ReactionId) {
      await http.post<void>(`${r(id)}/reactions`, { emoji_id: emojiId });
    },
  };
}

export function newCmdId(): string {
  const c = (globalThis as { crypto?: Crypto }).crypto;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  return `${Date.now().toString(16)}-${Math.random().toString(16).slice(2)}`;
}

// ---- the reducer ---------------------------------------------------------------------------------

export type RoomView = {
  snapshot: RoomSnapshot | null;
  /** The last rev applied (from a snapshot or a room.state event). */
  lastRev: number | null;
  invites: RoomInvite[];
  /** The newest invite that has not been dismissed (drives the toast). */
  toast: RoomInvite | null;
  /** The room's chat (kept across command replies, which carry none). */
  chat: ChatView;
};

export const EMPTY_VIEW: RoomView = { snapshot: null, lastRev: null, invites: [], toast: null, chat: EMPTY_CHAT };

/** "chat": fetch messages after `afterSeq` (a seq gap after a reconnect). */
export type Effect = "none" | "snapshot" | "invites" | "chat";

type Ev = { type: string; data: unknown };

/** One live event in, the next view and what the caller must fetch (if anything)
 * out. Pure: no I/O. Events for another room are ignored. */
export function reduceEvent(
  view: RoomView,
  ev: Ev,
  nowMs = 0,
): { view: RoomView; effect: Effect; afterSeq?: number } {
  const snap = view.snapshot;
  const d = (ev.data ?? {}) as Record<string, unknown>;
  switch (ev.type) {
    case "hub.hello":
      return { view, effect: "snapshot" };
    case "room.invite": {
      const invite = normalizeInvite(d as unknown as RoomInvite);
      if (!invite.room_id) return { view, effect: "none" };
      const rest = view.invites.filter((i) => i.room_id !== invite.room_id);
      return { view: { ...view, invites: [invite, ...rest], toast: invite }, effect: "none" };
    }
    case "room.state": {
      if (!snap || d.room_id !== snap.room.id) return { view, effect: "none" };
      const state = d as unknown as RoomStateData;
      const act = revAction(view.lastRev, state.rev);
      if (act === "ignore") return { view, effect: "none" };
      if (act === "snapshot") return { view, effect: "snapshot" };
      return {
        view: { ...view, lastRev: state.rev, snapshot: { ...snap, state: { ...snap.state, ...state } } },
        effect: "none",
      };
    }
    case "room.queue": {
      if (!snap || d.room_id !== snap.room.id) return { view, effect: "none" };
      const q = d as unknown as QueueData;
      if (typeof q.queue_rev !== "number" || q.queue_rev <= (snap.queue_rev ?? 0)) return { view, effect: "none" };
      return { view: withQueue(view, q), effect: "none" };
    }
    case "room.members": {
      if (!snap || d.room_id !== snap.room.id) return { view, effect: "none" };
      const members = (d.members as RoomMember[]).map(normalizeMember);
      const me = members.find((m) => m.id === snap.me.user_id);
      return {
        view: {
          ...view,
          snapshot: {
            ...snap,
            members,
            me: me ? { ...snap.me, is_host: me.role === "host", has_control: me.has_control } : snap.me,
            room: { ...snap.room, host_user_id: members.find((m) => m.role === "host")?.id ?? snap.room.host_user_id },
          },
        },
        effect: "none",
      };
    }
    case "room.member_sync": {
      if (!snap || d.room_id !== snap.room.id) return { view, effect: "none" };
      const members = snap.members.map((m) => (m.id === d.user_id ? { ...m, sync: d.sync as SyncLabel } : m));
      return { view: { ...view, snapshot: { ...snap, members } }, effect: "none" };
    }
    case "room.message":
    case "room.message_deleted":
    case "room.reaction": {
      if (!snap || d.room_id !== snap.room.id) return { view, effect: "none" };
      const out = reduceChatEvent(view.chat, ev, nowMs);
      return {
        view: out.view === view.chat ? view : { ...view, chat: out.view },
        effect: out.effect === "fetch" ? "chat" : "none",
        afterSeq: out.afterSeq,
      };
    }
    case "room.ended":
    case "room.removed": {
      const gone = d.room_id as string;
      const invites = view.invites.filter((i) => i.room_id !== gone);
      const inRoom = snap !== null && snap.room.id === gone;
      return {
        view: {
          snapshot: inRoom ? null : snap,
          lastRev: inRoom ? null : view.lastRev,
          invites,
          toast: view.toast?.room_id === gone ? null : view.toast,
          chat: inRoom ? EMPTY_CHAT : view.chat,
        },
        effect: "invites",
      };
    }
    default:
      return { view, effect: "none" };
  }
}

/** Replace the room from a fresh snapshot (join, `GET /{id}`, `GET /current`, a
 * command's reply). */
export function withSnapshot(view: RoomView, snapshot: RoomSnapshot | null): RoomView {
  if (snapshot === null) return { ...view, snapshot: null, lastRev: null, chat: EMPTY_CHAT };
  const invites = view.invites.filter((i) => i.room_id !== snapshot.room.id);
  const chat = chatFromSnapshot(snapshot.room.id, snapshot.chat, view.chat);
  const { chat: _dropped, ...rest } = snapshot;
  void _dropped;
  return { ...view, snapshot: rest, lastRev: snapshot.state.rev, invites, chat };
}

/** Apply a queue (a `room.queue` event or a queue route's reply). The whole list comes with
 * it, so nothing needs fetching; an older revision than the one held is ignored. */
export function withQueue(view: RoomView, q: QueueData): RoomView {
  const snap = view.snapshot;
  if (!snap || q.queue_rev < (snap.queue_rev ?? 0)) return view;
  const n = normalizeQueueData(q);
  return {
    ...view,
    snapshot: {
      ...snap,
      queue: n.queue,
      queue_rev: n.queue_rev,
      state: { ...snap.state, next_media_file_id: n.next_media_file_id, handover_at_ms: n.handover_at_ms },
    },
  };
}

export function withInvites(view: RoomView, invites: RoomInvite[]): RoomView {
  const toast = view.toast && invites.some((i) => i.room_id === view.toast?.room_id) ? view.toast : null;
  return { ...view, invites, toast };
}
