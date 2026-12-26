// Every string the app's room UI shows about other people, built in one place from cleaned text
// (roomText.ts, the mirror of the server's clean_label). Components put these into <Text> children
// only, so a display name or a title is always plain text however it reached the app (spec 10.3,
// Range C acceptance 6). No blurbs (spec 11): labels, counts and the invite line only.
import { memberStatus, STATUS_LABEL } from "./roomView";
import type { RoomInvite, RoomMember, RoomSnapshot } from "./rooms";
import { cleanName, cleanTitle } from "./roomText";
import type { ChatMessage, ChatView } from "./roomChat";

export const LABELS = {
  watchTogether: "Watch together",
  invite: "Invite",
  join: "Join",
  decline: "Decline",
  leave: "Leave",
  endRoom: "End room",
  remove: "Remove",
  canControl: "Can control",
  everyoneCanControl: "Everyone can control",
  makeHost: "Make host",
  invites: "Invites",
  host: "Host",
  noInvites: "No invites",
} as const;

/** "<name> invited you to <title>" (the toast / banner line). */
export function inviteLine(invite: Pick<RoomInvite, "host" | "title">): string {
  return `${cleanName(invite.host?.display_name)} invited you to ${cleanTitle(invite.title)}`;
}

/** The count shown beside Invites (Account row, TV header). Null hides it. */
export function inviteCount(n: number): string | null {
  if (!Number.isFinite(n) || n <= 0) return null;
  return n > 99 ? "99+" : String(Math.floor(n));
}

export type StripItem = {
  key: string;
  name: string;
  host: boolean;
  status: "away" | "buffering" | null;
  /** Spoken label: the name plus the status and the host mark. */
  a11y: string;
};

/** The member strip (TV player, phone room bar): one entry per member, host first. */
export function memberStrip(snapshot: Pick<RoomSnapshot, "members">): StripItem[] {
  const members = [...snapshot.members].sort((a, b) => Number(b.role === "host") - Number(a.role === "host"));
  return members.map((m: RoomMember) => {
    const name = cleanName(m.display_name);
    const status = memberStatus(m);
    const host = m.role === "host";
    const a11y = [name, host ? LABELS.host : null, status ? STATUS_LABEL[status] : null].filter(Boolean).join(", ");
    return { key: m.id, name, host, status, a11y };
  });
}

/** The room's title line. */
export function roomTitle(snapshot: Pick<RoomSnapshot, "room">): string {
  return cleanTitle(snapshot.room.title);
}

export const CHAT_LABELS = {
  chat: "Chat",
  close: "Close",
  send: "Send",
  delete: "Delete",
  deleted: "Message deleted",
  message: "Message",
  empty: "No messages",
  reactions: "Reactions",
} as const;

/** The TV strip's lines (Q7): the last 3 messages, oldest first. */
export function tvChatLines(chat: Pick<ChatView, "messages">): ChatMessage[] {
  return chat.messages.slice(-3);
}
