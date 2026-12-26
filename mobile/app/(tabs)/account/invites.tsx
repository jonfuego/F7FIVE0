import { useRouter } from "expo-router";
import React from "react";
import { ScrollView, StyleSheet } from "react-native";

import { InviteList } from "@/room/InviteList";
import { useRoom } from "@/room/RoomContext";
import { LABELS } from "@/room/roomLabels";
import { roomWatchPath } from "@/room/roomView";
import { spacing } from "@/state/theme";
import { BackButton } from "@/ui/BackButton";
import { Screen } from "@/ui/Screen";

/** Watch Together invites (GET /api/rooms/invites, kept fresh by the room session). */
export default function InvitesScreen(): React.ReactElement {
  const { view, actions } = useRoom();
  const router = useRouter();
  return (
    <Screen title={LABELS.invites} right={<BackButton fallback="/account" />}>
      <ScrollView contentContainerStyle={styles.content}>
        <InviteList
          invites={view.invites}
          onJoin={(roomId) => {
            void actions
              ?.join(roomId)
              .then((snap) => {
                {
                  const path = roomWatchPath(snap);
                  if (path) router.push(path);
                }
              })
              .catch(() => undefined);
          }}
          onDecline={(roomId) => void actions?.decline(roomId).catch(() => undefined)}
        />
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  content: { paddingVertical: spacing.md },
});
