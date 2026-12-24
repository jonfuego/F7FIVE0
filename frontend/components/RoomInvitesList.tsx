// The Invites list (gear menu): one row per pending invite with Join and Decline.
// Text from other people is cleaned and rendered as text nodes only.

import { cleanName, cleanTitle } from "@/lib/room-text";
import type { RoomInvite } from "@/lib/rooms";

export function RoomInvitesList({
  invites,
  onJoin,
  onDecline,
}: {
  invites: readonly RoomInvite[];
  onJoin: (roomId: string) => void;
  onDecline: (roomId: string) => void;
}) {
  if (invites.length === 0) {
    return (
      <p className="px-3 py-2 text-sm text-ink-3" data-testid="room-invites-empty">
        No invites
      </p>
    );
  }
  return (
    <ul className="m-0 list-none p-0" data-testid="room-invites">
      {invites.map((i) => (
        <li key={i.room_id} className="flex flex-col gap-2 px-3 py-2 text-sm text-ink">
          <span className="[overflow-wrap:anywhere]">
            {cleanName(i.host?.display_name)} · {cleanTitle(i.title)}
          </span>
          <span className="flex gap-2">
            <button type="button" className="rounded-md bg-ink px-2 py-0.5 text-bg" onClick={() => onJoin(i.room_id)}>
              Join
            </button>
            <button type="button" className="rounded-md border border-line px-2 py-0.5" onClick={() => onDecline(i.room_id)}>
              Decline
            </button>
          </span>
        </li>
      ))}
    </ul>
  );
}
