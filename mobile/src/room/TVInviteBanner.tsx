// The TV's invite banner on Home: the same line as the phone with Join and Decline as focusable
// buttons. Names and titles go through roomLabels into <Text> children only.
import React from "react";
import { StyleSheet, Text, View } from "react-native";

import { colors, fonts, radius, spacing } from "@/state/theme";
import { TVPressable } from "@/tv/TVPressable";
import { inviteLine, LABELS } from "./roomLabels";
import type { InviteBannerProps } from "./InviteBanner";

export function TVInviteBanner({ invite, onJoin, onDecline }: InviteBannerProps): React.ReactElement {
  const line = inviteLine(invite);
  return (
    <View style={styles.banner} accessibilityLabel={line}>
      <Text style={styles.line} numberOfLines={1}>
        {line}
      </Text>
      <TVPressable
        onPress={onJoin}
        accessibilityRole="button"
        accessibilityLabel={LABELS.join}
        style={[styles.btn, styles.join]}
        focusStyle={styles.focus}
      >
        <Text style={styles.joinTxt}>{LABELS.join}</Text>
      </TVPressable>
      <TVPressable
        onPress={onDecline}
        accessibilityRole="button"
        accessibilityLabel={LABELS.decline}
        style={styles.btn}
        focusStyle={styles.focus}
      >
        <Text style={styles.btnTxt}>{LABELS.decline}</Text>
      </TVPressable>
    </View>
  );
}

const styles = StyleSheet.create({
  banner: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    marginHorizontal: spacing.xl,
    marginBottom: spacing.md,
    padding: spacing.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  line: { flex: 1, color: colors.text, fontFamily: fonts.uiSemiBold, fontSize: 18 },
  btn: { paddingHorizontal: spacing.lg, paddingVertical: spacing.sm, borderRadius: 999, backgroundColor: colors.surfaceHi },
  join: { backgroundColor: colors.accent },
  focus: { backgroundColor: colors.surfaceHi },
  joinTxt: { color: colors.onHive, fontFamily: fonts.uiSemiBold, fontSize: 16 },
  btnTxt: { color: colors.text, fontFamily: fonts.uiSemiBold, fontSize: 16 },
});
