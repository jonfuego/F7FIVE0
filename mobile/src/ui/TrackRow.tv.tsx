import React from "react";
import { StyleSheet, Text, View } from "react-native";

import type { SongRow } from "@/api/types";
import { trackStatusText, type TrackDownloadStatus } from "@/download/albumStatus";
import { colors, fonts, radius, spacing } from "@/state/theme";
import { TVPressable } from "@/tv/TVPressable";
import { TV_CONTROL, TV_TYPE } from "@/tv/tvTheme";
import { Artwork } from "./Artwork";
import type { TrackRowMenuDeps } from "./trackRowMenuActions";

interface TrackRowProps {
  title: string;
  subtitle?: string | null;
  artPath?: string | null;
  active?: boolean;
  onPress: () => void;
  onLongPress?: () => void;
  downloadStatus?: TrackDownloadStatus;
  downloadProgress?: number;
  menu?: {
    song: SongRow;
    playSongs: TrackRowMenuDeps["playSongs"];
    playNext: TrackRowMenuDeps["playNext"];
    addToQueue: TrackRowMenuDeps["addToQueue"];
  };
  /** TV: take the remote's focus when the screen opens. */
  hasTVPreferredFocus?: boolean;
}

/** TV variant of the track row: a 44 dp row with a ring on focus. The phone's 3-dot menu and download
 * marks are touch features and are left off; Select plays the row. */
export function TrackRow({
  title,
  subtitle,
  artPath,
  active,
  onPress,
  onLongPress,
  downloadStatus,
  hasTVPreferredFocus,
}: TrackRowProps): React.ReactElement {
  const statusText = downloadStatus ? trackStatusText(downloadStatus) : null;
  const baseLabel = subtitle ? `${title}, ${subtitle}` : title;
  return (
    <TVPressable
      onPress={onPress}
      onLongPress={onLongPress}
      hasTVPreferredFocus={hasTVPreferredFocus}
      accessibilityRole="button"
      accessibilityLabel={statusText ? `${baseLabel}, ${statusText}` : baseLabel}
      style={[styles.row, active && styles.active]}
      focusStyle={styles.focused}
    >
      <Artwork path={artPath} size={TV_CONTROL.rowArt} rounded />
      <View style={styles.meta}>
        <Text style={[styles.title, active && styles.activeText]} numberOfLines={1}>
          {title}
        </Text>
        {subtitle ? (
          <Text style={styles.subtitle} numberOfLines={1}>
            {subtitle}
          </Text>
        ) : null}
      </View>
    </TVPressable>
  );
}

const styles = StyleSheet.create({
  row: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.lg,
    minHeight: TV_CONTROL.row,
    paddingVertical: spacing.xs,
    paddingHorizontal: spacing.md,
    borderRadius: radius.md,
  },
  active: { backgroundColor: colors.surface },
  focused: { backgroundColor: colors.surfaceAlt },
  meta: { flex: 1 },
  title: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.button, color: colors.text },
  activeText: { color: colors.hiveText },
  subtitle: { fontFamily: fonts.ui, fontSize: TV_TYPE.caption, color: colors.textMuted },
});
