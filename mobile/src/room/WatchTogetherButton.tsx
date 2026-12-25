// "Watch together" beside Play (movie page, episode rows). It opens the invite picker for the title;
// nothing while rooms are off.
import { useRouter } from "expo-router";
import React from "react";
import { Pressable, StyleSheet, Text, type StyleProp, type ViewStyle } from "react-native";

import { colors, fonts, MIN_TOUCH, radius, spacing } from "@/state/theme";
import { useRoom } from "./RoomContext";
import { LABELS } from "./roomLabels";

export function WatchTogetherButton({
  mediaFileId,
  compact = false,
  style,
}: {
  mediaFileId: string;
  compact?: boolean;
  style?: StyleProp<ViewStyle>;
}): React.ReactElement | null {
  const { enabled } = useRoom();
  const router = useRouter();
  if (!enabled) return null;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={LABELS.watchTogether}
      onPress={() => router.push(`/room/${mediaFileId}`)}
      style={({ pressed }) => [compact ? styles.compact : styles.btn, pressed && styles.pressed, style]}
    >
      <Text style={styles.txt}>{LABELS.watchTogether}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  btn: {
    minHeight: MIN_TOUCH,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
    justifyContent: "center",
  },
  compact: { minHeight: MIN_TOUCH, paddingHorizontal: spacing.sm, justifyContent: "center" },
  pressed: { opacity: 0.7 },
  txt: { color: colors.text, fontFamily: fonts.uiSemiBold },
});
