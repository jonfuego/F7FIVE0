// The TV Home banner wired to the room session: the newest invite (or the first still open); Join opens
// the room's title in the player, Decline drops the invite.
import { useRouter } from "expo-router";
import React from "react";

import { useRoom } from "./RoomContext";
import { roomWatchPath } from "./roomView";
import { TVInviteBanner } from "./TVInviteBanner";

export function TVRoomInviteBanner(): React.ReactElement | null {
  const room = useRoom();
  const router = useRouter();
  const invite = room.enabled ? room.view.toast ?? room.view.invites[0] ?? null : null;
  const actions = room.actions;
  if (!invite || !actions) return null;
  return (
    <TVInviteBanner
      invite={invite}
      onJoin={() => {
        void actions
          .join(invite.room_id)
          .then((snap) => {
            {
              const path = roomWatchPath(snap);
              if (path) router.push(path);
            }
          })
          .catch(() => undefined);
      }}
      onDecline={() => void actions.decline(invite.room_id).catch(() => undefined)}
    />
  );
}
