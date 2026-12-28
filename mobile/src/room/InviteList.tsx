// The list behind the Invites row: one entry per open invite with Join and Decline.
import React from "react";
import { StyleSheet, Text, View } from "react-native";

import { colors, spacing } from "@/state/theme";
import { InviteBanner } from "./InviteBanner";
import { LABELS } from "./roomLabels";
import type { RoomInvite } from "./rooms";

export function InviteList({
  invites,
  onJoin,
  onDecline,
}: {
  invites: RoomInvite[];
  onJoin: (roomId: string) => void;
  onDecline: (roomId: string) => void;
}): React.ReactElement {
  if (invites.length === 0) {
    return <Text style={styles.empty}>{LABELS.noInvites}</Text>;
  }
  return (
    <View style={styles.list}>
      {invites.map((i) => (
        <InviteBanner key={i.room_id} invite={i} onJoin={() => onJoin(i.room_id)} onDecline={() => onDecline(i.room_id)} />
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  list: { gap: spacing.md },
  empty: { color: colors.textMuted, padding: spacing.lg },
});
