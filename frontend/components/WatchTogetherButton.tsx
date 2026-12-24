"use client";

// "Watch together" beside Play on a movie page and an episode row. Opens a small
// picker of the people who can see the title (GET /api/rooms/people), creates the
// room with the chosen invites and opens the player in it. Shown only while rooms
// are on, for a kind a room supports, and when the visitor is not already in one.

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Users } from "lucide-react";
import { Icon } from "@/components/Icon";
import { cleanName } from "@/lib/room-text";
import { roomsApi, roomStore, useRoomState } from "@/lib/room-store";
import { canOfferWatchTogether } from "@/lib/room-view";
import type { Person } from "@/lib/rooms";

export function WatchTogetherButton({
  mediaFileId,
  kind,
  className = "btn ghost",
  wrapperClass = "",
}: {
  mediaFileId: string;
  kind: string;
  className?: string;
  wrapperClass?: string;
}) {
  const st = useRoomState();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [people, setPeople] = useState<Person[] | null>(null);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  if (!canOfferWatchTogether(st.active, kind) || st.view.snapshot) return null;

  async function openPicker() {
    setOpen(true);
    roomStore.clearError();
    try {
      setPeople(await roomsApi.people(mediaFileId));
    } catch {
      setPeople([]);
    }
  }

  async function go() {
    setBusy(true);
    const snap = await roomStore.create(mediaFileId, { inviteUserIds: [...chosen] });
    setBusy(false);
    if (snap) router.push(`/watch/${mediaFileId}?room=${snap.room.id}`);
  }

  return (
    <span className={`relative inline-block ${wrapperClass}`.trim()}>
      <button type="button" className={className} onClick={() => void openPicker()} aria-expanded={open}>
        <Icon icon={Users} size={16} /> Watch together
      </button>
      {open ? (
        <div role="dialog" aria-label="Invite" className="absolute left-0 top-full z-20 mt-2 min-w-[14rem] border border-line bg-surface-2 p-3 text-sm text-ink">
          {people === null ? null : people.length === 0 ? (
            <p className="m-0 text-ink-3">No one to invite</p>
          ) : (
            <ul className="m-0 mb-2 list-none p-0">
              {people.map((p) => (
                <li key={p.id}>
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={chosen.has(p.id)}
                      onChange={(e) => {
                        const next = new Set(chosen);
                        if (e.target.checked) next.add(p.id);
                        else next.delete(p.id);
                        setChosen(next);
                      }}
                    />
                    {cleanName(p.display_name)}
                  </label>
                </li>
              ))}
            </ul>
          )}
          {st.error ? (
            <p role="alert" className="m-0 mb-2 text-danger">
              {st.error}
            </p>
          ) : null}
          <span className="flex gap-2">
            <button type="button" className="rounded-md bg-ink px-3 py-1 text-bg" disabled={busy} onClick={() => void go()}>
              Invite
            </button>
            <button type="button" className="rounded-md border border-line px-3 py-1" onClick={() => setOpen(false)}>
              Cancel
            </button>
          </span>
        </div>
      ) : null}
    </span>
  );
}
