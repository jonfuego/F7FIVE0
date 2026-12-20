// The TV detail layout shared by movies, shows, music video releases and artists: key art behind a poster
// and the title, facts, tagline and overview at 10-foot sizes, then a row of buttons whose FIRST one takes
// the remote's focus (Play or Resume), then whatever the screen lists (episodes, tracks, releases).
// TV code only.
import React from "react";
import { Image, PixelRatio, ScrollView, StyleSheet, Text, View } from "react-native";

import { artWidthFor, resolveArtUri } from "@/api/media";
import { useApi } from "@/state/auth";
import { colors, fonts, radius, spacing } from "@/state/theme";
import { Backdrop } from "@/ui/Backdrop";
import { Icon } from "@/ui/Icon";
import { TV_READING_MAX_WIDTH, TV_TYPE } from "./layout";
import { TV_CONTROL, TV_HEIGHT, TV_WIDTH } from "./tvTheme";
import { TVFocusZone } from "./TVFocusZone";
import { TVPressable } from "./TVPressable";

const POSTER_W = TV_WIDTH.detailPoster;

/** A 2:3 poster (or a square cover) that never crops. */
export function TVPoster({ path, square, width = POSTER_W }: { path?: string | null; square?: boolean; width?: number }): React.ReactElement {
  const api = useApi();
  const uri = resolveArtUri(path, artWidthFor(width, PixelRatio.get()));
  const [failed, setFailed] = React.useState(false);
  const isServerArt = !!path && !/^https?:\/\//i.test(path);
  const frame = { width, height: square ? width : Math.round(width * 1.5), borderRadius: radius.sm, backgroundColor: colors.surfaceAlt };
  if (!uri || failed) return <View style={frame} />;
  return (
    <Image
      source={{ uri, headers: isServerArt ? api.authHeaders() : undefined }}
      onError={() => setFailed(true)}
      style={frame}
      resizeMode="cover"
      accessibilityIgnoresInvertColors
    />
  );
}

export interface TVActionProps {
  label: string;
  onPress: () => void;
  icon?: React.ComponentProps<typeof Icon>["icon"];
  primary?: boolean;
  /** The first button on the screen takes the remote's focus. */
  preferred?: boolean;
  disabled?: boolean;
}

export function TVAction({ label, onPress, icon, primary, preferred, disabled }: TVActionProps): React.ReactElement {
  return (
    <TVPressable
      hasTVPreferredFocus={preferred}
      disabled={disabled}
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={label}
      style={[styles.action, primary ? styles.actionPrimary : styles.actionSecondary, disabled && { opacity: 0.5 }]}
      focusStyle={primary ? styles.actionPrimaryFocused : styles.actionSecondaryFocused}
    >
      {icon ? <Icon icon={icon} size={TV_CONTROL.iconGlyph} color={primary ? colors.onHive : colors.text} fill={primary} /> : null}
      <Text style={[styles.actionText, primary && styles.actionTextPrimary]} numberOfLines={1}>
        {label}
      </Text>
    </TVPressable>
  );
}

interface TVDetailProps {
  backdropPath?: string | null;
  posterPath?: string | null;
  square?: boolean;
  title: string;
  facts?: string | null;
  tagline?: string | null;
  overview?: string | null;
  /** Small credit lines under the buttons ("Directed by", "Cast"). */
  credits?: { label: string; text: string }[];
  actions: React.ReactNode;
  children?: React.ReactNode;
}

export function TVDetail({ backdropPath, posterPath, square, title, facts, tagline, overview, credits, actions, children }: TVDetailProps): React.ReactElement {
  return (
    <TVFocusZone>
      <ScrollView contentContainerStyle={styles.scroll} showsVerticalScrollIndicator={false}>
        <Backdrop path={backdropPath ?? posterPath} height={TV_HEIGHT.backdrop}>
          <View style={styles.hero}>
            <TVPoster path={posterPath} square={square} />
            <View style={styles.heroText}>
              <Text style={styles.title} numberOfLines={2} accessibilityRole="header">
                {title}
              </Text>
              {facts ? <Text style={styles.facts}>{facts}</Text> : null}
              {tagline ? <Text style={styles.tagline}>{tagline}</Text> : null}
              {overview ? (
                <Text style={styles.overview} numberOfLines={3}>
                  {overview}
                </Text>
              ) : null}
            </View>
          </View>
        </Backdrop>
        <View style={styles.actions}>{actions}</View>
        {(credits ?? []).map((c) => (
          <Text key={c.label} style={styles.credit} numberOfLines={2}>
            <Text style={styles.creditLabel}>{c.label}  </Text>
            {c.text}
          </Text>
        ))}
        {children}
      </ScrollView>
    </TVFocusZone>
  );
}

const styles = StyleSheet.create({
  scroll: { paddingBottom: spacing.xxl * 2 },
  hero: { flexDirection: "row", gap: spacing.lg, alignItems: "flex-end", paddingBottom: spacing.md },
  heroText: { flex: 1, gap: spacing.xs, justifyContent: "flex-end" },
  title: { fontFamily: fonts.display, fontSize: TV_TYPE.display, color: colors.text },
  facts: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.nav, color: colors.hiveText },
  tagline: { fontFamily: fonts.ui, fontSize: TV_TYPE.body, fontStyle: "italic", color: colors.textMuted },
  overview: { fontFamily: fonts.ui, fontSize: TV_TYPE.body, color: colors.text, maxWidth: TV_READING_MAX_WIDTH, marginTop: spacing.xs },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: spacing.lg, paddingVertical: spacing.lg },
  action: { flexDirection: "row", alignItems: "center", gap: spacing.sm, minHeight: TV_CONTROL.button, paddingHorizontal: spacing.lg, borderRadius: 999 },
  actionPrimary: { backgroundColor: colors.accent },
  actionPrimaryFocused: { backgroundColor: colors.hiveHover },
  actionSecondary: { backgroundColor: colors.surface },
  actionSecondaryFocused: { backgroundColor: colors.surfaceHi },
  actionText: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.button, color: colors.text },
  actionTextPrimary: { color: colors.onHive, fontFamily: fonts.uiBold },
  credit: { fontFamily: fonts.ui, fontSize: TV_TYPE.body, color: colors.textMuted, marginTop: spacing.sm, maxWidth: TV_READING_MAX_WIDTH },
  creditLabel: { fontFamily: fonts.mono, fontSize: TV_TYPE.caption, color: colors.textFaint, letterSpacing: 1 },
});
