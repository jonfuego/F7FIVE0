import { CheckCheck } from "lucide-react-native";
import React from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";

import type { PodcastEpisodeRow } from "@/api/types";
import { colors, fonts, MIN_TOUCH, radius, spacing, typography } from "@/state/theme";
import { Artwork } from "./Artwork";
import { Icon } from "./Icon";
import { episodeLabel, episodeStateLabel } from "./podcastState";

export const IN_PROGRESS_ITEM_WIDTH = 148;

interface Props {
  ep: PodcastEpisodeRow;
  onOpen: () => void;
  onMarkListened: () => void;
  disabled?: boolean;
}

/** One In progress episode: its art, the season / number and title, the show, how much is left, and a
 * Mark listened button. Tapping the item opens the episode on its show screen; it does not play. */
export function InProgressItem({ ep, onOpen, onMarkListened, disabled }: Props): React.ReactElement {
  const label = episodeLabel(ep);
  const left = episodeStateLabel(ep.state, ep.duration_sec);
  return (
    <View style={styles.item}>
      <Pressable
        onPress={onOpen}
        accessibilityRole="button"
        accessibilityLabel={`${label}, ${ep.podcast_title ?? ""}, ${left}`}
        style={({ pressed, focused }) => [styles.open, focused && styles.focused, pressed && styles.pressed]}
      >
        <Artwork path={ep.art_url} size={IN_PROGRESS_ITEM_WIDTH} />
        <Text style={styles.title} numberOfLines={2}>
          {label}
        </Text>
        {ep.podcast_title ? (
          <Text style={styles.show} numberOfLines={1}>
            {ep.podcast_title}
          </Text>
        ) : null}
        <Text style={styles.left} numberOfLines={1}>
          {left}
        </Text>
      </Pressable>
      <Pressable
        onPress={onMarkListened}
        disabled={disabled}
        accessibilityRole="button"
        accessibilityLabel={`Mark ${label} listened`}
        style={({ pressed }) => [styles.mark, disabled && styles.off, pressed && styles.pressed]}
      >
        <Icon icon={CheckCheck} size={16} color={colors.text} />
        <Text style={styles.markTxt}>Mark listened</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  item: { width: IN_PROGRESS_ITEM_WIDTH, marginBottom: spacing.md, gap: spacing.xs },
  open: { borderRadius: radius.md },
  pressed: { opacity: 0.7 },
  off: { opacity: 0.5 },
  focused: { borderWidth: 2, borderColor: colors.accent },
  title: { fontFamily: fonts.uiSemiBold, fontSize: 12, fontWeight: "600", color: colors.text, marginTop: spacing.xs },
  show: { ...typography.caption },
  left: { fontFamily: fonts.mono, fontSize: 10, color: colors.accent },
  mark: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: spacing.xs,
    minHeight: MIN_TOUCH,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.line,
  },
  markTxt: { ...typography.caption, color: colors.text },
});
