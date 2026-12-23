import React from "react";
import { StyleSheet, Text, View } from "react-native";

import { colors, fonts, radius, spacing } from "@/state/theme";
import { atLeast, TV_MIN } from "@/tv/sizes";
import { TVPressable } from "@/tv/TVPressable";
import { TV_TYPE } from "@/tv/tvTheme";
import { Artwork } from "./Artwork";

interface TileProps {
  title: string;
  subtitle?: string | null;
  artPath?: string | null;
  size: number;
  onPress: () => void;
  round?: boolean;
  compact?: boolean;
  showSubtitle?: boolean;
  /** TV: take the remote's focus when the screen opens. */
  hasTVPreferredFocus?: boolean;
  /** TV: called each time the remote lands on this tile. */
  onFocusGain?: () => void;
}

/** TV variant of the cover tile (Metro picks it over Tile.tsx in the EXPO_TV build). Always shows the
 * title and subtitle, 14 sp and 12 sp, and draws the shared focus ring around the whole tile. */
export function Tile({
  title,
  subtitle,
  artPath,
  size,
  onPress,
  round,
  hasTVPreferredFocus,
  onFocusGain,
}: TileProps): React.ReactElement {
  const w = atLeast(size, TV_MIN.tile);
  return (
    <TVPressable
      onPress={onPress}
      hasTVPreferredFocus={hasTVPreferredFocus}
      onFocusGain={onFocusGain}
      accessibilityRole="button"
      accessibilityLabel={subtitle ? `${title}, ${subtitle}` : title}
      style={[styles.tile, { width: w + spacing.sm * 2 }]}
      focusStyle={styles.focused}
    >
      <Artwork path={artPath} size={w} rounded={round} />
      <View style={{ width: w }}>
        <Text style={styles.title} numberOfLines={1}>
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
  tile: { padding: spacing.sm - 4, marginBottom: spacing.sm, borderRadius: radius.md, alignItems: "center" },
  focused: { backgroundColor: colors.surfaceAlt },
  title: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.body, color: colors.text, marginTop: spacing.xs },
  subtitle: { fontFamily: fonts.ui, fontSize: TV_TYPE.caption, color: colors.textMuted },
});
