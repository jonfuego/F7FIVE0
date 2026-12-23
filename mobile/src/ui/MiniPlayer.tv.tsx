import { useRouter } from "expo-router";
import { Pause, Play, RotateCw, SkipForward } from "lucide-react-native";
import React from "react";
import { StyleSheet, Text, View } from "react-native";

import { usePlayer } from "@/player/PlayerProvider";
import { colors, fonts, radius, spacing } from "@/state/theme";
import { TVPressable } from "@/tv/TVPressable";
import { TV_CONTROL, TV_TYPE } from "@/tv/tvTheme";
import { useTVLayout } from "@/tv/useTVLayout";
import { Artwork } from "./Artwork";
import { IconButton } from "./IconButton.tv";

/** TV variant of the persistent mini player: sits under the screen, one focus stop for "open the full
 * player" plus play / pause and next, each with a ring. The phone's 3-dot track menu is not on TV. */
export function MiniPlayer(): React.ReactElement | null {
  const { nowPlaying, isPlaying, togglePlay, next, hasQueue, skipBy } = usePlayer();
  const router = useRouter();
  const { insets } = useTVLayout();

  if (!hasQueue || !nowPlaying) return null;

  return (
    <View style={[styles.wrap, { paddingHorizontal: insets.h, paddingBottom: insets.v }]}>
      <TVPressable
        onPress={() => router.push("/now-playing")}
        accessibilityRole="button"
        accessibilityLabel={`Now playing ${nowPlaying.title}. Open full player.`}
        style={styles.open}
        focusStyle={styles.openFocused}
      >
        <Artwork path={nowPlaying.artPath} size={TV_CONTROL.rowArt} rounded />
        <View style={styles.meta}>
          <Text style={styles.title} numberOfLines={1}>
            {nowPlaying.title}
          </Text>
          {nowPlaying.artist ? (
            <Text style={styles.artist} numberOfLines={1}>
              {nowPlaying.artist}
            </Text>
          ) : null}
        </View>
      </TVPressable>
      <IconButton
        icon={isPlaying ? Pause : Play}
        onPress={togglePlay}
        accessibilityLabel={isPlaying ? "Pause" : "Play"}
        fill
      />
      {nowPlaying.kind === "podcast" ? (
        <IconButton icon={RotateCw} onPress={() => void skipBy(1)} accessibilityLabel="Forward 30 seconds" />
      ) : (
        <IconButton icon={SkipForward} onPress={next} accessibilityLabel="Next track" fill />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingVertical: spacing.sm,
    backgroundColor: colors.surface,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: colors.border,
  },
  open: { flex: 1, flexDirection: "row", alignItems: "center", gap: spacing.md, borderRadius: radius.md, padding: 2 },
  openFocused: { backgroundColor: colors.surfaceAlt },
  meta: { flex: 1 },
  title: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.button, color: colors.text },
  artist: { fontFamily: fonts.ui, fontSize: TV_TYPE.caption, color: colors.textMuted },
});
