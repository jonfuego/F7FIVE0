// The Invites row in the Account tab, with its own count (spec 11: independent of Requests, fed by
// GET /api/rooms/invites through the room session). Shown whenever rooms are enabled.
import React from "react";
import { Pressable, StyleSheet, Text } from "react-native";

import { colors, fonts, MIN_TOUCH, radius, spacing, typography } from "@/state/theme";
import { inviteCount, LABELS } from "./roomLabels";

export function InvitesRow({ count, onPress }: { count: number; onPress: () => void }): React.ReactElement {
  const badge = inviteCount(count);
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={badge ? `${LABELS.invites}, ${badge}` : LABELS.invites}
      style={styles.link}
    >
      <Text style={styles.linkText}>{LABELS.invites}</Text>
      {badge ? <Text style={styles.badge}>{badge}</Text> : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  link: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    minHeight: MIN_TOUCH + 8,
    paddingHorizontal: spacing.md,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    marginVertical: spacing.sm,
  },
  linkText: { ...typography.body, flex: 1, fontWeight: "600" },
  badge: { color: colors.accent, fontFamily: fonts.uiSemiBold },
});
