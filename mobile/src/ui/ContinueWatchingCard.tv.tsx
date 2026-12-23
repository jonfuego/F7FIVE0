import { Play, PlayCircle } from "lucide-react-native";
import React, { useState } from "react";
import { Image, PixelRatio, StyleSheet, Text, View } from "react-native";

import { artWidthFor, resolveArtUri } from "@/api/media";
import { useApi } from "@/state/auth";
import { colors, fonts, radius, spacing } from "@/state/theme";
import { atLeast, TV_MIN } from "@/tv/sizes";
import { TVPressable } from "@/tv/TVPressable";
import { TV_CONTROL, TV_RING_STYLE, TV_TYPE } from "@/tv/tvTheme";
import { Icon } from "./Icon";

interface ContinueWatchingCardProps {
  title: string;
  subtitle?: string | null;
  artPath?: string | null;
  positionSec?: number | null;
  durationSec?: number | null;
  width: number;
  onPress: () => void;
  artFit?: "cover" | "contain";
  hasTVPreferredFocus?: boolean;
  /** TV: called each time the remote lands on this card. */
  onFocusGain?: () => void;
}

export function remainingLabel(positionSec?: number | null, durationSec?: number | null): string | null {
  if (!durationSec || durationSec <= 0 || positionSec == null) return null;
  const left = Math.max(0, durationSec - positionSec);
  const m = Math.round(left / 60);
  if (m <= 0) return "Almost done";
  if (m < 60) return `${m} min left`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m left`;
}

/** TV variant of the 16:9 resume card: wide, 14 sp title, a ring on focus. */
export function ContinueWatchingCard({
  title,
  subtitle,
  artPath,
  positionSec,
  durationSec,
  width: phoneWidth,
  onPress,
  artFit = "cover",
  hasTVPreferredFocus,
  onFocusGain,
}: ContinueWatchingCardProps): React.ReactElement {
  const width = atLeast(phoneWidth, TV_MIN.wide);
  const api = useApi();
  const uri = resolveArtUri(artPath, artWidthFor(width, PixelRatio.get()));
  const [failed, setFailed] = useState(false);
  const height = Math.round((width * 9) / 16);
  const isServerArt = !!artPath && !/^https?:\/\//i.test(artPath);
  const headers = isServerArt ? api.authHeaders() : undefined;
  const pct =
    durationSec && durationSec > 0 && positionSec != null ? Math.max(0, Math.min(1, positionSec / durationSec)) : 0;
  const left = remainingLabel(positionSec, durationSec);
  const frame = { width, height };

  return (
    <TVPressable
      onPress={onPress}
      hasTVPreferredFocus={hasTVPreferredFocus}
      onFocusGain={onFocusGain}
      accessibilityRole="button"
      accessibilityLabel={left ? `${title}, ${left}` : title}
      style={[styles.card, { width: width + TV_RING_STYLE.room }]}
      focusStyle={styles.focused}
    >
      <View style={[styles.frame, frame]}>
        {uri && !failed ? (
          <Image
            source={{ uri, headers }}
            onError={() => setFailed(true)}
            style={[styles.art, frame]}
            resizeMode={artFit}
            accessibilityIgnoresInvertColors
          />
        ) : (
          <View style={[styles.placeholder, frame]}>
            <Icon icon={PlayCircle} size={TV_CONTROL.rowArt} color={colors.textFaint} />
          </View>
        )}
        <View style={styles.overlay}>
          <Icon icon={Play} size={Math.round(TV_CONTROL.playDisc * 0.55)} color={colors.background} fill />
        </View>
        {left ? <Text style={styles.badge}>{left}</Text> : null}
        {pct > 0 ? (
          <View style={styles.progressTrack}>
            <View style={[styles.progressFill, { width: `${pct * 100}%` }]} />
          </View>
        ) : null}
      </View>
      <Text style={styles.title} numberOfLines={1}>
        {title}
      </Text>
      {subtitle ? (
        <Text style={styles.subtitle} numberOfLines={1}>
          {subtitle}
        </Text>
      ) : null}
    </TVPressable>
  );
}

const styles = StyleSheet.create({
  card: { marginBottom: spacing.sm, borderRadius: radius.md },
  focused: { backgroundColor: colors.surfaceAlt },
  frame: { borderRadius: radius.sm, overflow: "hidden", backgroundColor: colors.surfaceAlt },
  art: { position: "absolute", left: 0, top: 0 },
  placeholder: { alignItems: "center", justifyContent: "center" },
  overlay: {
    position: "absolute",
    alignSelf: "center",
    top: "50%",
    marginTop: -TV_CONTROL.playDisc / 2,
    width: TV_CONTROL.playDisc,
    height: TV_CONTROL.playDisc,
    borderRadius: TV_CONTROL.playDisc / 2,
    backgroundColor: colors.accent,
    alignItems: "center",
    justifyContent: "center",
  },
  badge: {
    position: "absolute",
    left: 6,
    bottom: 8,
    fontFamily: fonts.uiSemiBold,
    fontSize: TV_TYPE.caption,
    color: colors.text,
    textShadowColor: "rgba(0,0,0,0.9)",
    textShadowRadius: 4,
  },
  progressTrack: { position: "absolute", left: 0, right: 0, bottom: 0, height: 4, backgroundColor: "rgba(0,0,0,0.5)" },
  progressFill: { height: 4, backgroundColor: colors.accent },
  title: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.body, color: colors.text, marginTop: spacing.xs },
  subtitle: { fontFamily: fonts.ui, fontSize: TV_TYPE.caption, color: colors.textMuted },
});
