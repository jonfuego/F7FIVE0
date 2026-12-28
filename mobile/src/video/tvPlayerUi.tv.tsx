// The TV player's controls, options panel, Up Next card and error screen (Metro picks this file over
// tvPlayerUi.ts in the EXPO_TV build). Everything on screen is a TVPressable with the shared ring, sized
// for a sofa on the 960 dp canvas (sizes in tvTheme), inside the overscan margins.
import { LinearGradient } from "expo-linear-gradient";
import { Captions, Check, Pause, Play, SkipForward, SlidersHorizontal, Volume2 } from "lucide-react-native";
import React from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { colors, fonts, radius, spacing } from "@/state/theme";
import { useTVBack } from "@/tv/useTVBack";
import type { BackLayer } from "@/tv/backPolicy";
import { TV_TYPE } from "@/tv/layout";
import { TV_CONTROL, TV_HEIGHT, TV_WIDTH } from "@/tv/tvTheme";
import { TVFocusZone } from "@/tv/TVFocusZone";
import { TVPressable } from "@/tv/TVPressable";
import { useTVLayout } from "@/tv/useTVLayout";
import { Icon } from "@/ui/Icon";
import { formatClock } from "./transport";
import type { TVControlsProps, TVPanelProps, TVPlayerErrorProps, TVUpNextProps } from "./tvPlayerTypes";
import type { TvPanel } from "./tvPlayerModel";

export function useTVPlayerBack(layers: BackLayer[]): void {
  useTVBack(layers);
}

function TrackButton({
  panel,
  icon,
  label,
  value,
  returnFocusTo,
  onOpen,
  onActivity,
}: {
  panel: TvPanel;
  icon: React.ComponentProps<typeof Icon>["icon"];
  label: string;
  value: string;
  returnFocusTo: TvPanel | null;
  onOpen: (p: TvPanel) => void;
  onActivity: () => void;
}): React.ReactElement {
  return (
    <TVPressable
      hasTVPreferredFocus={returnFocusTo === panel}
      onPress={() => onOpen(panel)}
      onFocusGain={onActivity}
      accessibilityRole="button"
      accessibilityLabel={`${label}: ${value}`}
      style={styles.trackBtn}
      focusStyle={styles.trackBtnFocused}
    >
      <Icon icon={icon} size={TV_CONTROL.iconGlyph} color="#fff" />
      <View>
        <Text style={styles.trackLabel}>{label}</Text>
        <Text style={styles.trackValue} numberOfLines={1}>
          {value}
        </Text>
      </View>
    </TVPressable>
  );
}

export function TVPlayerControls(p: TVControlsProps): React.ReactElement {
  const { insets } = useTVLayout();
  const frac = p.duration > 0 ? Math.max(0, Math.min(1, p.position / p.duration)) : 0;
  return (
    <View style={StyleSheet.absoluteFill} pointerEvents="box-none">
      <LinearGradient colors={["rgba(0,0,0,0.75)", "transparent"]} style={styles.topScrim} pointerEvents="none" />
      <View style={[styles.top, { paddingHorizontal: insets.h, paddingTop: insets.v }]} pointerEvents="none">
        <Text style={styles.title} numberOfLines={1}>
          {p.title}
        </Text>
      </View>

      <View style={styles.centre} pointerEvents="box-none">
        {/* Read-only in a Watch Together room: no Play/Pause at all (spec 3.7). */}
        {p.onTogglePause === null ? null : (
        <TVFocusZone trap={["left", "right"]} style={styles.centreZone}>
          <TVPressable
            hasTVPreferredFocus
            onPress={p.onTogglePause}
            onFocusChange={p.onSeekZoneChange}
            onFocusGain={p.onActivity}
            accessibilityRole="button"
            accessibilityLabel={p.paused ? "Play" : "Pause"}
            style={styles.playBtn}
            focusStyle={styles.playBtnFocused}
          >
            <Icon icon={p.paused ? Play : Pause} size={TV_CONTROL.iconGlyph * 2} color="#fff" fill />
          </TVPressable>
        </TVFocusZone>
        )}
      </View>

      <LinearGradient colors={["transparent", "rgba(0,0,0,0.85)"]} style={styles.bottomScrim} pointerEvents="none" />
      <View style={[styles.bottom, { paddingHorizontal: insets.h, paddingBottom: insets.v }]}>
        <View style={styles.bar} accessibilityLabel={`Elapsed ${formatClock(p.position)}`}>
          <View style={[styles.barFill, { width: `${frac * 100}%` }]} />
        </View>
        <View style={styles.timeRow}>
          <Text style={styles.time}>{formatClock(p.position)}</Text>
          <Text style={styles.time}>-{formatClock(Math.max(0, p.duration - p.position))}</Text>
        </View>
        <TVFocusZone trap={["left", "right", "down"]} style={styles.buttonZone}>
          <View style={styles.buttonRow}>
            {p.skip ? (
              <TVPressable
                onPress={p.skip.onPress}
                onFocusGain={p.onActivity}
                accessibilityRole="button"
                accessibilityLabel={p.skip.label}
                style={styles.skipBtn}
                focusStyle={styles.skipBtnFocused}
              >
                <Icon icon={SkipForward} size={TV_CONTROL.iconGlyph} color={colors.onHive} fill />
                <Text style={styles.skipText}>{p.skip.label}</Text>
              </TVPressable>
            ) : null}
            <TrackButton panel="subtitles" icon={Captions} label="Subtitles" value={p.summary.subtitles} returnFocusTo={p.returnFocusTo} onOpen={p.onOpenPanel} onActivity={p.onActivity} />
            <TrackButton panel="audio" icon={Volume2} label="Audio" value={p.summary.audio} returnFocusTo={p.returnFocusTo} onOpen={p.onOpenPanel} onActivity={p.onActivity} />
            <TrackButton panel="options" icon={SlidersHorizontal} label="Quality and speed" value={p.summary.options} returnFocusTo={p.returnFocusTo} onOpen={p.onOpenPanel} onActivity={p.onActivity} />
          </View>
        </TVFocusZone>
      </View>
    </View>
  );
}

export function TVOptionsPanel({ title, sections, preferredKey, onPick }: TVPanelProps): React.ReactElement {
  const { insets } = useTVLayout();
  return (
    <View style={styles.panelBackdrop}>
      <TVFocusZone trap={["up", "down", "left", "right"]} style={[styles.panel, { paddingVertical: insets.v, paddingRight: insets.h }]}>
        <Text style={styles.panelTitle} accessibilityRole="header">
          {title}
        </Text>
        <ScrollView showsVerticalScrollIndicator={false}>
          {sections.map((s, i) => (
            <View key={s.title ?? `section-${i}`}>
              {s.title ? <Text style={styles.sectionTitle}>{s.title}</Text> : null}
              {s.rows.length === 0 && s.empty ? <Text style={styles.empty}>{s.empty}</Text> : null}
              {s.rows.map((r) => (
                <TVPressable
                  key={r.key}
                  hasTVPreferredFocus={r.key === preferredKey}
                  onPress={() => onPick(r.pick)}
                  accessibilityRole="button"
                  accessibilityLabel={r.label}
                  accessibilityState={{ selected: r.selected }}
                  style={styles.row}
                  focusStyle={styles.rowFocused}
                >
                  <Text style={[styles.rowText, r.selected && styles.rowTextOn]} numberOfLines={1}>
                    {r.label}
                  </Text>
                  {r.selected ? <Icon icon={Check} size={TV_CONTROL.iconGlyph} color={colors.hiveText} /> : null}
                </TVPressable>
              ))}
            </View>
          ))}
        </ScrollView>
      </TVFocusZone>
    </View>
  );
}

export function TVUpNextCard({ title, secondsLeft, onPlayNow, onCancel }: TVUpNextProps): React.ReactElement {
  const { insets } = useTVLayout();
  return (
    <View style={[styles.upNext, { right: insets.h, bottom: insets.v }]} accessibilityLabel={`Up Next ${title}, playing in ${secondsLeft} seconds`}>
      <TVFocusZone trap={["up", "down", "left", "right"]} style={styles.upNextZone}>
        <Text style={styles.upNextLabel}>UP NEXT</Text>
        <Text style={styles.upNextTitle} numberOfLines={2}>
          {title}
        </Text>
        <Text style={styles.upNextCount}>Playing in {secondsLeft}s</Text>
        <View style={styles.upNextRow}>
          <TVPressable
            hasTVPreferredFocus
            onPress={onPlayNow}
            accessibilityRole="button"
            accessibilityLabel="Play next episode now"
            style={styles.upNextPlay}
            focusStyle={styles.skipBtnFocused}
          >
            <Icon icon={Play} size={TV_CONTROL.iconGlyph} color={colors.onHive} fill />
            <Text style={styles.skipText}>Play now</Text>
          </TVPressable>
          <TVPressable onPress={onCancel} accessibilityRole="button" accessibilityLabel="Cancel Up Next" style={styles.upNextCancel} focusStyle={styles.trackBtnFocused}>
            <Text style={styles.trackValue}>Cancel</Text>
          </TVPressable>
        </View>
      </TVFocusZone>
    </View>
  );
}

export function TVPlayerError({ message, onRetry, onClose }: TVPlayerErrorProps): React.ReactElement {
  return (
    <View style={styles.errorWrap}>
      <Text style={styles.errorText}>{message}</Text>
      <TVFocusZone trap={["left", "right"]} style={styles.errorZone}>
        <View style={styles.errorRow}>
          <TVPressable hasTVPreferredFocus onPress={onRetry} accessibilityRole="button" accessibilityLabel="Retry" style={styles.upNextPlay} focusStyle={styles.skipBtnFocused}>
            <Text style={styles.skipText}>Retry</Text>
          </TVPressable>
          <TVPressable onPress={onClose} accessibilityRole="button" accessibilityLabel="Close" style={styles.upNextCancel} focusStyle={styles.trackBtnFocused}>
            <Text style={styles.trackValue}>Close</Text>
          </TVPressable>
        </View>
      </TVFocusZone>
    </View>
  );
}

const styles = StyleSheet.create({
  topScrim: { position: "absolute", left: 0, right: 0, top: 0, height: 110 },
  top: { position: "absolute", left: 0, right: 0, top: 0 },
  title: { fontFamily: fonts.uiBold, fontSize: TV_TYPE.heading, color: "#fff" },
  centre: { ...StyleSheet.absoluteFillObject, alignItems: "center", justifyContent: "center" },
  centreZone: { flex: 0, alignItems: "center", justifyContent: "center", padding: spacing.lg },
  playBtn: { width: TV_HEIGHT.playButton, height: TV_HEIGHT.playButton, borderRadius: TV_HEIGHT.playButton / 2, alignItems: "center", justifyContent: "center", backgroundColor: "rgba(0,0,0,0.55)" },
  playBtnFocused: { backgroundColor: colors.accent },
  bottomScrim: { position: "absolute", left: 0, right: 0, bottom: 0, height: 180 },
  bottom: { position: "absolute", left: 0, right: 0, bottom: 0 },
  bar: { height: 5, borderRadius: 3, backgroundColor: "rgba(255,255,255,0.3)", overflow: "hidden" },
  barFill: { height: 5, backgroundColor: colors.accent },
  timeRow: { flexDirection: "row", justifyContent: "space-between", marginTop: spacing.xs, marginBottom: spacing.md },
  time: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.body, color: "#fff" },
  buttonZone: { flex: 0 },
  buttonRow: { flexDirection: "row", gap: spacing.lg, alignItems: "center" },
  trackBtn: { flexDirection: "row", alignItems: "center", gap: spacing.md, minHeight: TV_CONTROL.button, paddingHorizontal: spacing.md, borderRadius: radius.md, backgroundColor: "rgba(255,255,255,0.14)" },
  trackBtnFocused: { backgroundColor: "rgba(255,255,255,0.3)" },
  trackLabel: { fontFamily: fonts.mono, fontSize: TV_TYPE.caption, color: "rgba(255,255,255,0.75)" },
  trackValue: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.body, color: "#fff", maxWidth: TV_WIDTH.trackValue },
  skipBtn: { flexDirection: "row", alignItems: "center", gap: spacing.sm, minHeight: TV_CONTROL.button, paddingHorizontal: spacing.lg, borderRadius: 999, backgroundColor: colors.accent },
  skipBtnFocused: { backgroundColor: colors.hiveHover },
  skipText: { fontFamily: fonts.uiBold, fontSize: TV_TYPE.button, color: colors.onHive },
  panelBackdrop: { ...StyleSheet.absoluteFillObject, backgroundColor: "rgba(0,0,0,0.6)", alignItems: "flex-end" },
  panel: { flex: 0, height: "100%", width: TV_WIDTH.playerPanel, paddingLeft: spacing.lg, backgroundColor: colors.bg2 },
  panelTitle: { fontFamily: fonts.display, fontSize: TV_TYPE.heading, color: colors.text, marginBottom: spacing.md },
  sectionTitle: { fontFamily: fonts.mono, fontSize: TV_TYPE.caption, letterSpacing: 2, color: colors.textMuted, marginTop: spacing.lg, marginBottom: spacing.xs },
  empty: { fontFamily: fonts.ui, fontSize: TV_TYPE.body, color: colors.textMuted },
  row: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", minHeight: TV_CONTROL.row, paddingHorizontal: spacing.md, borderRadius: radius.md },
  rowFocused: { backgroundColor: colors.surfaceHi },
  rowText: { flex: 1, fontFamily: fonts.uiMedium, fontSize: TV_TYPE.body, color: colors.text },
  rowTextOn: { fontFamily: fonts.uiBold, color: colors.hiveText },
  upNext: { position: "absolute", width: TV_WIDTH.upNext, padding: spacing.md, borderRadius: radius.md, backgroundColor: "rgba(11,6,4,0.94)", borderWidth: 1, borderColor: colors.line },
  upNextZone: { flex: 0, gap: spacing.xs },
  upNextLabel: { fontFamily: fonts.mono, fontSize: TV_TYPE.caption, letterSpacing: 2, color: colors.textMuted },
  upNextTitle: { fontFamily: fonts.uiBold, fontSize: TV_TYPE.button, color: colors.text },
  upNextCount: { fontFamily: fonts.mono, fontSize: TV_TYPE.body, color: colors.hiveText },
  upNextRow: { flexDirection: "row", gap: spacing.md, marginTop: spacing.md },
  upNextPlay: { flexDirection: "row", alignItems: "center", gap: spacing.sm, minHeight: TV_CONTROL.button, paddingHorizontal: spacing.lg, borderRadius: 999, backgroundColor: colors.accent },
  upNextCancel: { minHeight: TV_CONTROL.button, paddingHorizontal: spacing.lg, borderRadius: 999, justifyContent: "center", backgroundColor: "rgba(255,255,255,0.14)" },
  errorWrap: { flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: "#000", gap: spacing.lg },
  errorText: { fontFamily: fonts.ui, fontSize: TV_TYPE.heading, color: "#fff" },
  errorZone: { flex: 0 },
  errorRow: { flexDirection: "row", gap: spacing.lg },
});
