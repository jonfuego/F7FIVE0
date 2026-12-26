"use client";

// The "Invites" entry in the gear menu, with its own count (fed by
// GET /api/rooms/invites through the room store, never by notifications). Opens
// the Invites list in place. Hidden while rooms are off.

import { useState } from "react";
import { useRouter } from "next/navigation";
import { RoomInvitesList } from "@/components/RoomInvitesList";
import { roomStore, useRoomState } from "@/lib/room-store";
import { roomWatchHref } from "@/lib/room-view";

export function RoomInvitesEntry({ onNavigate }: { onNavigate: () => void }) {
  const st = useRoomState();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  if (!st.active) return null;
  const invites = st.view.invites;

  async function join(roomId: string) {
    const snap = await roomStore.join(roomId);
    const href = snap ? roomWatchHref(snap) : null;
    if (snap) onNavigate();                      // a music room plays in place: nothing to open
    if (href) router.push(href);
  }

  return (
    <div data-testid="room-invites-entry">
      <button
        type="button"
        className="gear-item"
        role="menuitem"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        Invites
        {invites.length > 0 ? (
          <span className="update-badge" role="status" aria-label={`${invites.length} invites`}>
            {invites.length}
          </span>
        ) : null}
      </button>
      {open ? (
        <RoomInvitesList invites={invites} onJoin={(id) => void join(id)} onDecline={(id) => void roomStore.decline(id)} />
      ) : null}
    </div>
  );
}
