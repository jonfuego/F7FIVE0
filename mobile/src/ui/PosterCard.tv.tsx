import { Check, Film, Music } from "lucide-react-native";
import React, { useState } from "react";
import { Image, PixelRatio, StyleSheet, Text, View } from "react-native";

import { artWidthFor, resolveArtUri } from "@/api/media";
import { useApi } from "@/state/auth";
import { colors, fonts, radius, spacing } from "@/state/theme";
import { atLeast, TV_MIN } from "@/tv/sizes";
import { TVPressable } from "@/tv/TVPressable";
import { TV_CONTROL, TV_RING_STYLE, TV_TYPE } from "@/tv/tvTheme";
import { Icon } from "./Icon";

interface PosterCardProps {
  title: string;
  meta?: string | null;
  artPath?: string | null;
  width: number;
  square?: boolean;
  round?: boolean;
  watched?: boolean;
  progress?: number;
  onPress: () => void;
  compact?: boolean;
  onPlay?: () => void;
  /** TV: take the remote's focus when the screen opens. */
  hasTVPreferredFocus?: boolean;
  /** TV: called each time the remote lands on this poster (the screen's info panel listens). */
  onFocusGain?: () => void;
}

function tintFor(title: string): string {
  let h = 0;
  for (let i = 0; i < title.length; i += 1) h = (h * 31 + title.charCodeAt(i)) % 360;
  return `hsl(${h}, 22%, 16%)`;
}

/** TV variant of the poster card (resolved over PosterCard.tsx only in the EXPO_TV build): large,
 * always titled with its year or details, a visible ring on focus, and no touch-only play spot. */
export function PosterCard({
  title,
  meta,
  artPath,
  width: phoneWidth,
  square,
  round,
  watched,
  progress = 0,
  onPress,
  hasTVPreferredFocus,
  onFocusGain,
}: PosterCardProps): React.ReactElement {
  const width = atLeast(phoneWidth, TV_MIN.poster);
  const api = useApi();
  const uri = resolveArtUri(artPath, artWidthFor(width, PixelRatio.get()));
  const [failed, setFailed] = useState(false);
  const height = square ? width : Math.round(width * 1.5);
  const isServerArt = !!artPath && !/^https?:\/\//i.test(artPath);
  const headers = isServerArt ? api.authHeaders() : undefined;
  const frame = {
    width,
    height,
    borderRadius: round ? radius.md : radius.sm,
    backgroundColor: tintFor(title),
  };
  const pct = Math.max(0, Math.min(1, progress));

  return (
    <TVPressable
      onPress={onPress}
      hasTVPreferredFocus={hasTVPreferredFocus}
      onFocusGain={onFocusGain}
      accessibilityRole="button"
      accessibilityLabel={meta ? `${title}, ${meta}` : title}
      style={[styles.card, { width: width + TV_RING_STYLE.room }]}
      focusStyle={styles.focused}
    >
      <View style={[styles.frame, frame]}>
        {uri && !failed ? (
          <Image
            source={{ uri, headers }}
            onError={() => setFailed(true)}
            style={[styles.art, frame]}
            resizeMode="cover"
            accessibilityIgnoresInvertColors
          />
        ) : (
          <View style={[styles.placeholder, frame]}>
            <Icon icon={square ? Music : Film} size={Math.round(width * 0.28)} color={colors.textFaint} />
          </View>
        )}
        {watched ? (
          <View style={styles.check}>
            <Icon icon={Check} size={Math.round(TV_CONTROL.badge * 0.6)} color={colors.background} />
          </View>
        ) : null}
        {pct > 0 ? (
          <View style={styles.progressTrack}>
            <View style={[styles.progressFill, { width: `${pct * 100}%` }]} />
          </View>
        ) : null}
      </View>
      <Text style={styles.title} numberOfLines={1}>
        {title}
      </Text>
      {meta ? (
        <Text style={styles.meta} numberOfLines={1}>
          {meta}
        </Text>
      ) : null}
    </TVPressable>
  );
}

const styles = StyleSheet.create({
  card: { padding: 0, marginBottom: spacing.sm, borderRadius: radius.md },
  focused: { backgroundColor: colors.surfaceAlt },
  frame: { overflow: "hidden" },
  art: { position: "absolute", left: 0, top: 0 },
  placeholder: { alignItems: "center", justifyContent: "center" },
  check: {
    position: "absolute",
    top: 4,
    right: 4,
    width: TV_CONTROL.badge,
    height: TV_CONTROL.badge,
    borderRadius: TV_CONTROL.badge / 2,
    backgroundColor: colors.accent,
    alignItems: "center",
    justifyContent: "center",
  },
  progressTrack: { position: "absolute", left: 0, right: 0, bottom: 0, height: 4, backgroundColor: "rgba(0,0,0,0.5)" },
  progressFill: { height: 4, backgroundColor: colors.accent },
  title: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.body, color: colors.text, marginTop: spacing.xs },
  meta: { fontFamily: fonts.ui, fontSize: TV_TYPE.caption, color: colors.textMuted },
});
