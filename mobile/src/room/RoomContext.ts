// The room context: what screens read (the current room, invites, whether rooms are on) and the
// actions they call. Kept apart from RoomProvider so a component (and its render test) can import the
// hook without the provider's native imports.
import { createContext, useContext } from "react";

import type { RoomClient } from "./roomClient";
import type { RoomSessionState } from "./roomSession";
import type { CommandType, RoomSnapshot } from "./rooms";
import { EMPTY_CHAT, type ReactionId } from "./roomChat";

export type RoomActions = {
  create(mediaFileId: string, opts?: { startSec?: number; inviteUserIds?: string[] }): Promise<RoomSnapshot>;
  join(roomId: string): Promise<RoomSnapshot>;
  decline(roomId: string): Promise<void>;
  leave(): Promise<void>;
  dismissToast(): void;
  command(type: CommandType, posMs?: number): Promise<void>;
  report(r: { state: "ready" | "buffering" | "catching_up"; has_player: boolean; pos_ms: number }): void;
  applySnapshot(snapshot: RoomSnapshot): void;
  sendMessage(text: string): Promise<boolean>;
  deleteMessage(messageId: string): Promise<void>;
  react(emojiId: ReactionId): Promise<void>;
  pruneReactions(): void;
  /** Music rooms (Range E): a room on the first track with the rest queued, and the queue edits. */
  createMusic(mediaFileIds: string[], opts?: { inviteUserIds?: string[] }): Promise<RoomSnapshot | null>;
  queueAdd(mediaFileIds: string[]): Promise<void>;
  queueRemove(itemId: string): Promise<void>;
  queueMove(itemId: string, toIndex: number): Promise<void>;
};

export type RoomContextValue = RoomSessionState & {
  /** `rooms.enabled` from /api/client/features, and signed in. */
  enabled: boolean;
  actions: RoomActions | null;
  /** The rooms HTTP API for host actions and the invite list (null while rooms are off). */
  api: RoomClient["rooms"] | null;
};

export const ROOM_OFF: RoomContextValue = {
  view: { snapshot: null, lastRev: null, invites: [], toast: null, chat: EMPTY_CHAT },
  away: false,
  live: false,
  chatError: null,
  enabled: false,
  actions: null,
  api: null,
};

export const RoomContext = createContext<RoomContextValue>(ROOM_OFF);

export function useRoom(): RoomContextValue {
  return useContext(RoomContext);
}

/** The open room, if this user is in one. */
export function useCurrentRoom(): RoomSnapshot | null {
  return useContext(RoomContext).view.snapshot;
}
