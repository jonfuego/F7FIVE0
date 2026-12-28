// "Watch together" beside Play (movie page, episode rows) and "Listen together" on music (an album: the
// track files, in order). It opens the invite picker; nothing while rooms are off.
import { useRouter } from "expo-router";
import React from "react";
import { Pressable, StyleSheet, Text, type StyleProp, type ViewStyle } from "react-native";

import { colors, fonts, MIN_TOUCH, radius, spacing } from "@/state/theme";
import { useRoom } from "./RoomContext";
import { LABELS } from "./roomLabels";

export function WatchTogetherButton({
  mediaFileId,
  mediaFileIds,
  compact = false,
  style,
}: {
  mediaFileId: string;
  /** Music: every track to play, in order (the first is `mediaFileId`). Makes this "Listen together". */
  mediaFileIds?: string[];
  compact?: boolean;
  style?: StyleProp<ViewStyle>;
}): React.ReactElement | null {
  const { enabled } = useRoom();
  const router = useRouter();
  if (!enabled) return null;
  const music = !!mediaFileIds && mediaFileIds.length > 0;
  const label = music ? LABELS.listenTogether : LABELS.watchTogether;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      onPress={() =>
        music
          ? router.push({ pathname: "/room/[mediaFileId]", params: { mediaFileId, tracks: mediaFileIds.join(",") } })
          : router.push(`/room/${mediaFileId}`)
      }
      style={({ pressed }) => [compact ? styles.compact : styles.btn, pressed && styles.pressed, style]}
    >
      <Text style={styles.txt}>{label}</Text>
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
