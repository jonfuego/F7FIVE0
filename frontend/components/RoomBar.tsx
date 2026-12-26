// The room bar on the watch page: the title, the members with their status icons,
// and, for the host, the per-member menu (Can control, Make host, Remove) plus
// Everyone can control, End room. Everyone gets Leave. Presentational: the page
// hands in the snapshot and the actions. Names and titles are cleaned again here
// and only ever rendered as text nodes.

import { Hourglass, WifiOff } from "lucide-react";
import { Icon } from "@/components/Icon";
import { cleanName, cleanTitle } from "@/lib/room-text";
import type { RoomMember, RoomSnapshot } from "@/lib/rooms";
import { memberActions, memberStatus, STATUS_LABEL } from "@/lib/room-view";

export type RoomBarActions = {
  leave: () => void;
  end: () => void;
  setControl: (userId: string, value: boolean) => void;
  setEveryone: (value: boolean) => void;
  makeHost: (userId: string) => void;
  remove: (userId: string) => void;
  next?: () => void;
};

function StatusIcon({ member }: { member: RoomMember }) {
  const s = memberStatus(member);
  if (s === null) return null;
  return (
    <span className="text-ink-3" role="img" aria-label={STATUS_LABEL[s]} title={STATUS_LABEL[s]}>
      <Icon icon={s === "away" ? WifiOff : Hourglass} size={14} />
    </span>
  );
}

function MemberRow({ snapshot, member, actions }: { snapshot: RoomSnapshot; member: RoomMember; actions: RoomBarActions }) {
  const can = memberActions(snapshot, member);
  const name = cleanName(member.display_name);
  return (
    <li className="flex items-center gap-2 text-sm text-ink" data-testid="room-member">
      <span className="min-w-0 [overflow-wrap:anywhere]">{name}</span>
      {member.role === "host" ? <span className="caption text-ink-3">Host</span> : null}
      <StatusIcon member={member} />
      {can.canToggleControl || can.canMakeHost || can.canRemove ? (
        <details className="relative">
          <summary className="cursor-pointer list-none px-1" aria-label={`Menu for ${name}`}>
            ⋯
          </summary>
          <div className="absolute right-0 z-10 flex min-w-[10rem] flex-col gap-1 border border-line bg-surface-2 p-2">
            {can.canToggleControl ? (
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={member.can_control}
                  onChange={(e) => actions.setControl(member.id, e.target.checked)}
                />
                Can control
              </label>
            ) : null}
            {can.canMakeHost ? (
              <button type="button" className="text-left" onClick={() => actions.makeHost(member.id)}>
                Make host
              </button>
            ) : null}
            {can.canRemove ? (
              <button type="button" className="text-left" onClick={() => actions.remove(member.id)}>
                Remove
              </button>
            ) : null}
          </div>
        </details>
      ) : null}
    </li>
  );
}

export function RoomBar({
  snapshot,
  actions,
  error,
}: {
  snapshot: RoomSnapshot;
  actions: RoomBarActions;
  error?: string | null;
}) {
  const iAmHost = snapshot.me.is_host;
  return (
    <section
      aria-label="Watch together"
      data-testid="room-bar"
      className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line bg-surface-1 px-4 py-2"
    >
      <span className="title-3 min-w-0 text-ink [overflow-wrap:anywhere]" data-testid="room-title">
        {cleanTitle(snapshot.room.title)}
      </span>
      <ul className="m-0 flex list-none flex-wrap items-center gap-x-4 gap-y-1 p-0">
        {snapshot.members.map((m) => (
          <MemberRow key={m.id} snapshot={snapshot} member={m} actions={actions} />
        ))}
      </ul>
      <span className="ml-auto flex flex-wrap items-center gap-2">
        {iAmHost ? (
          <label className="flex items-center gap-2 text-sm text-ink">
            <input
              type="checkbox"
              checked={snapshot.room.everyone_controls}
              onChange={(e) => actions.setEveryone(e.target.checked)}
            />
            Everyone can control
          </label>
        ) : null}
        {snapshot.me.has_control && (snapshot.room.media_kind === "episode" || snapshot.room.media_kind === "track") && actions.next ? (
          <button type="button" className="rounded-md border border-line px-3 py-1 text-sm" onClick={actions.next}>
            Next
          </button>
        ) : null}
        {iAmHost ? (
          <button type="button" className="rounded-md border border-line px-3 py-1 text-sm" onClick={actions.end}>
            End room
          </button>
        ) : null}
        <button type="button" className="rounded-md border border-line px-3 py-1 text-sm" onClick={actions.leave}>
          Leave
        </button>
      </span>
      {error ? (
        <span role="alert" className="w-full text-sm text-danger">
          {error}
        </span>
      ) : null}
    </section>
  );
}
