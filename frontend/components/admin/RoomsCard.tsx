// The Admin Rooms card: every room (open or ended; an ended room stays until an
// admin deletes it) with End, Messages and, once ended, Delete; the settings (on
// or off, member limit); and the open room's chat with a Delete per message (Q6).
// Presentational; /admin/rooms hands in the data. Hosts' names, titles and chat
// bodies are other people's text: cleaned again here and rendered as text nodes
// only.

import { cleanBody, type ChatMessage } from "@/lib/room-chat";
import { cleanName, cleanTitle } from "@/lib/room-text";

export type AdminRoom = {
  id: string;
  host: { id: string; display_name: string };
  title: string;
  media_kind: string;
  state: "open" | "ended";
  ended_reason: string | null;
  members: number;
  /** Live (not deleted) messages. */
  messages?: number;
  created_at: string | null;
  ended_at: string | null;
};

export type RoomSettings = { enabled: boolean; max_members: number };

export type AdminChat = { roomId: string; items: readonly ChatMessage[] };

const btn = "rounded-md border border-line px-2.5 py-1 text-xs";

export function AdminRoomChat({
  chat,
  onDelete,
  onClose,
  busy = false,
}: {
  chat: AdminChat;
  onDelete: (messageId: string) => void;
  onClose: () => void;
  busy?: boolean;
}) {
  return (
    <section aria-label="Room chat" className="flex flex-col gap-2" data-testid="admin-room-chat">
      <div className="flex items-center gap-2">
        <span className="title-3 text-ink">Messages</span>
        <button type="button" className={`${btn} ml-auto`} onClick={onClose}>
          Close
        </button>
      </div>
      {chat.items.length === 0 ? (
        <p className="text-sm text-ink-3">No messages</p>
      ) : (
        <ol className="m-0 flex list-none flex-col gap-2 p-0">
          {chat.items.map((m) => (
            <li key={m.seq} className="flex items-start gap-3 text-sm" data-testid="admin-chat-message">
              <span className="caption w-28 shrink-0 text-ink-3 [overflow-wrap:anywhere]">{cleanName(m.display_name)}</span>
              {m.deleted ? (
                <span className="flex-1 italic text-ink-3">Message deleted</span>
              ) : (
                <span className="flex-1 whitespace-pre-wrap text-ink [overflow-wrap:anywhere]">{cleanBody(m.body)}</span>
              )}
              {m.deleted ? null : (
                <button type="button" className={btn} disabled={busy} onClick={() => onDelete(m.id)}>
                  Delete
                </button>
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export function RoomsCard({
  rooms,
  settings,
  onSettings,
  onEnd,
  onMessages,
  onDeleteRoom,
  busy = false,
}: {
  rooms: readonly AdminRoom[];
  settings: RoomSettings;
  onSettings: (next: RoomSettings) => void;
  onEnd: (roomId: string) => void;
  onMessages?: (roomId: string) => void;
  onDeleteRoom?: (roomId: string) => void;
  busy?: boolean;
}) {
  return (
    <div className="flex flex-col gap-6" data-testid="admin-rooms">
      <section aria-label="Settings" className="flex flex-wrap items-center gap-4 text-sm text-ink">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={settings.enabled}
            disabled={busy}
            onChange={(e) => onSettings({ ...settings, enabled: e.target.checked })}
          />
          Enabled
        </label>
        <label className="flex items-center gap-2">
          Max members
          <input
            type="number"
            min={2}
            max={12}
            value={settings.max_members}
            disabled={busy}
            className="w-16 rounded-lg border border-line-strong bg-surface-1 px-2 py-1"
            onChange={(e) => onSettings({ ...settings, max_members: Number(e.target.value) })}
          />
        </label>
      </section>
      {rooms.length === 0 ? (
        <p className="text-sm text-ink-3" data-testid="admin-rooms-empty">
          No rooms
        </p>
      ) : (
        <table className="w-full text-left text-sm text-ink">
          <thead>
            <tr className="text-ink-3">
              <th className="py-1 pr-3 font-normal">Host</th>
              <th className="py-1 pr-3 font-normal">Title</th>
              <th className="py-1 pr-3 font-normal">Members</th>
              <th className="py-1 pr-3 font-normal">Messages</th>
              <th className="py-1 pr-3 font-normal">State</th>
              <th className="py-1 font-normal" />
            </tr>
          </thead>
          <tbody>
            {rooms.map((r) => (
              <tr key={r.id} data-testid="admin-room-row">
                <td className="py-1 pr-3 [overflow-wrap:anywhere]">{cleanName(r.host?.display_name)}</td>
                <td className="py-1 pr-3 [overflow-wrap:anywhere]">{cleanTitle(r.title)}</td>
                <td className="py-1 pr-3">{r.members}</td>
                <td className="py-1 pr-3">{r.messages ?? 0}</td>
                <td className="py-1 pr-3">{r.state === "open" ? "Open" : `Ended${r.ended_reason ? ` · ${r.ended_reason}` : ""}`}</td>
                <td className="flex flex-wrap gap-1 py-1">
                  {onMessages ? (
                    <button type="button" className={btn} disabled={busy} onClick={() => onMessages(r.id)}>
                      Messages
                    </button>
                  ) : null}
                  {r.state === "open" ? (
                    <button type="button" className={btn} disabled={busy} onClick={() => onEnd(r.id)}>
                      End room
                    </button>
                  ) : onDeleteRoom ? (
                    <button type="button" className={btn} disabled={busy} onClick={() => onDeleteRoom(r.id)}>
                      Delete room
                    </button>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
