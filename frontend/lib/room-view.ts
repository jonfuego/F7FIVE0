// Pure view rules for the room UI, kept apart from React so node:test covers them.

import type { RoomMember, RoomSnapshot, SyncLabel } from "./rooms.ts";

export type TransportMode = "local" | "room_control" | "room_readonly";

/** How the player's transport behaves. Not in a room: unchanged. In a room with
 * control: play, pause and seek become commands. Without control: no transport
 * controls are rendered at all (volume, tracks, subtitles and quality stay). */
export function transportMode(room: { hasControl: boolean } | null | undefined): TransportMode {
  if (!room) return "local";
  return room.hasControl ? "room_control" : "room_readonly";
}

export const SHOWS_PLAY_PAUSE: Record<TransportMode, boolean> = {
  local: true,
  room_control: true,
  room_readonly: false,
};

export const SHOWS_SEEK_HANDLE: Record<TransportMode, boolean> = {
  local: true,
  room_control: true,
  room_readonly: false,
};

/** The Cast launcher is hidden while in a room (Q8): a receiver can not run sync. */
export function castHidden(inRoom: boolean): boolean {
  return inRoom;
}

/** Which icon a member status shows, or null for a plain ready member. */
export function memberStatus(m: Pick<RoomMember, "presence" | "sync">): "away" | "buffering" | null {
  if (m.presence === "away" || m.sync === "away") return "away";
  if (m.sync === "buffering" || m.sync === "behind" || m.sync === "catching_up") return "buffering";
  return null;
}

export const STATUS_LABEL: Record<"away" | "buffering", string> = {
  away: "Away",
  buffering: "Buffering",
};

export function syncLabelIsWaiting(s: SyncLabel): boolean {
  return s === "buffering" || s === "behind" || s === "catching_up";
}

/** What the host's menu offers for one member. */
export function memberActions(
  snapshot: RoomSnapshot,
  member: RoomMember,
): { canMakeHost: boolean; canRemove: boolean; canToggleControl: boolean } {
  const iAmHost = snapshot.me.is_host;
  const isMe = member.id === snapshot.me.user_id;
  return {
    canMakeHost: iAmHost && !isMe && member.role !== "host",
    canRemove: iAmHost && !isMe,
    canToggleControl: iAmHost && member.role !== "host" && !snapshot.room.everyone_controls,
  };
}

/** The watch page follows the room: where it should be, or null if it is fine. */
export function routeForRoom(snapshot: RoomSnapshot | null, currentMediaFileId: string | undefined): string | null {
  if (!snapshot || snapshot.room.state !== "open" || snapshot.room.media_kind === "track") return null;
  const target = snapshot.state.media_file_id;
  if (!target || target === currentMediaFileId) return null;
  return `/watch/${target}?room=${snapshot.room.id}`;
}

/** Entry points show "Watch together" only for kinds a room supports, when rooms are on. */
export function canOfferWatchTogether(enabled: boolean, kind: string | null | undefined): boolean {
  return enabled && (kind === "movie" || kind === "episode" || kind === "music_video" || kind === "track");
}

/** A music room (Range E): its audio is driven by `RoomMusic`, not a /watch page. */
export function isMusicRoom(snapshot: { room: { media_kind: string } } | null | undefined): boolean {
  return snapshot?.room.media_kind === "track";
}

/** Where a joined room's player lives: nowhere to navigate for music (the dock plays it). */
export function roomWatchHref(snapshot: RoomSnapshot): string | null {
  if (isMusicRoom(snapshot) || !snapshot.state.media_file_id) return null;
  return `/watch/${snapshot.state.media_file_id}?room=${snapshot.room.id}`;
}

/** Who may change the queue: whoever controls the room. Everyone else sees it read-only. */
export function canEditQueue(snapshot: RoomSnapshot | null): boolean {
  return !!snapshot && isMusicRoom(snapshot) && snapshot.me.has_control;
}

/** What the queue panel offers for one row: the playing row can be removed (that advances)
 * only when something follows it; it never moves. Upcoming rows move up or down within
 * the upcoming part and can always be removed. */
export function queueRowActions(
  queue: readonly { current: boolean }[],
  index: number,
  editable: boolean,
): { canRemove: boolean; canMoveUp: boolean; canMoveDown: boolean } {
  if (!editable || index < 0 || index >= queue.length) return { canRemove: false, canMoveUp: false, canMoveDown: false };
  const row = queue[index];
  if (row.current) return { canRemove: queue.length > 1, canMoveUp: false, canMoveDown: false };
  const firstUpcoming = queue.findIndex((q) => q.current) + 1;       // no playing row: 0
  return { canRemove: true, canMoveUp: index > firstUpcoming, canMoveDown: index < queue.length - 1 };
}
