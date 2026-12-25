// The invite banner: "<name> invited you to <title>" with Join and Decline (spec 11). The phone shows
// it over any screen (root layout); the TV shows its own on Home (TVInviteBanner). Names and titles go
// through roomLabels into <Text> children only.
import React from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";

import { colors, fonts, MIN_TOUCH, radius, spacing } from "@/state/theme";
import { inviteLine, LABELS } from "./roomLabels";
import type { RoomInvite } from "./rooms";

export type InviteBannerProps = {
  invite: RoomInvite;
  onJoin: () => void;
  onDecline: () => void;
};

export function InviteBanner({ invite, onJoin, onDecline }: InviteBannerProps): React.ReactElement {
  const line = inviteLine(invite);
  return (
    <View style={styles.banner} accessibilityRole="alert" accessibilityLabel={line}>
      <Text style={styles.line} numberOfLines={2}>
        {line}
      </Text>
      <View style={styles.row}>
        <Pressable onPress={onJoin} accessibilityRole="button" accessibilityLabel={LABELS.join} style={styles.join}>
          <Text style={styles.joinTxt}>{LABELS.join}</Text>
        </Pressable>
        <Pressable
          onPress={onDecline}
          accessibilityRole="button"
          accessibilityLabel={LABELS.decline}
          style={styles.decline}
        >
          <Text style={styles.declineTxt}>{LABELS.decline}</Text>
        </Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  banner: {
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    padding: spacing.md,
    gap: spacing.sm,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
  },
  line: { color: colors.text, fontFamily: fonts.uiSemiBold, fontSize: 15 },
  row: { flexDirection: "row", gap: spacing.sm },
  join: {
    minHeight: MIN_TOUCH,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.md,
    backgroundColor: colors.accent,
    justifyContent: "center",
  },
  joinTxt: { color: colors.onHive, fontFamily: fonts.uiSemiBold },
  decline: { minHeight: MIN_TOUCH, paddingHorizontal: spacing.lg, justifyContent: "center" },
  declineTxt: { color: colors.text, fontFamily: fonts.uiSemiBold },
});
