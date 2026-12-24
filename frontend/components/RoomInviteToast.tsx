// The invite toast: "<name> invited you to <title>" with Join and Decline.
// Names and titles are other people's text: cleaned again here and rendered as
// React text nodes only (no HTML path exists in this file).

import { cleanName, cleanTitle } from "@/lib/room-text";
import type { RoomInvite } from "@/lib/rooms";

export function RoomInviteToast({
  invite,
  onJoin,
  onDecline,
}: {
  invite: RoomInvite;
  onJoin: () => void;
  onDecline: () => void;
}) {
  return (
    <div
      role="status"
      data-testid="room-invite-toast"
      className="fixed bottom-4 right-4 z-50 flex max-w-[min(92vw,26rem)] flex-wrap items-center gap-3 border border-line bg-surface-2 p-3 text-sm text-ink shadow-hive"
    >
      <span className="min-w-0 [overflow-wrap:anywhere]">
        {cleanName(invite.host?.display_name)} invited you to {cleanTitle(invite.title)}
      </span>
      <span className="flex gap-2">
        <button type="button" className="rounded-md bg-ink px-3 py-1 text-bg" onClick={onJoin}>
          Join
        </button>
        <button type="button" className="rounded-md border border-line px-3 py-1" onClick={onDecline}>
          Decline
        </button>
      </span>
    </div>
  );
}
