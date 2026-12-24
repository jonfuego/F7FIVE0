// The Admin Rooms card: the rooms list (open, and ended inside the retention
// window) with End, and the settings (on or off, member limit, retention days).
// Presentational; /admin/rooms hands in the data. Hosts' names and titles are
// other people's text: cleaned again here and rendered as text nodes only.

import { cleanName, cleanTitle } from "@/lib/room-text";

export type AdminRoom = {
  id: string;
  host: { id: string; display_name: string };
  title: string;
  media_kind: string;
  state: "open" | "ended";
  ended_reason: string | null;
  members: number;
  created_at: string | null;
  ended_at: string | null;
};

export type RoomSettings = { enabled: boolean; max_members: number; retention_days: number };

export function RoomsCard({
  rooms,
  settings,
  onSettings,
  onEnd,
  busy = false,
}: {
  rooms: readonly AdminRoom[];
  settings: RoomSettings;
  onSettings: (next: RoomSettings) => void;
  onEnd: (roomId: string) => void;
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
        <label className="flex items-center gap-2">
          Retention days
          <input
            type="number"
            min={1}
            max={365}
            value={settings.retention_days}
            disabled={busy}
            className="w-20 rounded-lg border border-line-strong bg-surface-1 px-2 py-1"
            onChange={(e) => onSettings({ ...settings, retention_days: Number(e.target.value) })}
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
                <td className="py-1 pr-3">{r.state === "open" ? "Open" : `Ended${r.ended_reason ? ` · ${r.ended_reason}` : ""}`}</td>
                <td className="py-1">
                  {r.state === "open" ? (
                    <button
                      type="button"
                      className="rounded-md border border-line px-2.5 py-1 text-xs"
                      disabled={busy}
                      onClick={() => onEnd(r.id)}
                    >
                      End room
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
