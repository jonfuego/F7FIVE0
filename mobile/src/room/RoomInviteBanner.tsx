// The phone's invite banner, wired to the room session: Join opens the room's title in the player.
import { useRouter } from "expo-router";
import React from "react";
import { StyleSheet, View } from "react-native";

import { spacing } from "@/state/theme";
import { InviteBanner } from "./InviteBanner";
import { useRoom } from "./RoomContext";
import { roomWatchPath } from "./roomView";

export function RoomInviteBanner(): React.ReactElement | null {
  const { enabled, view, actions } = useRoom();
  const router = useRouter();
  const invite = view.toast;
  if (!enabled || !actions || !invite) return null;
  return (
    <View style={styles.wrap} pointerEvents="box-none">
      <InviteBanner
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
            .catch(() => actions.dismissToast());
        }}
        onDecline={() => void actions.decline(invite.room_id).catch(() => actions.dismissToast())}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { position: "absolute", left: spacing.md, right: spacing.md, top: spacing.xl * 2 },
});
