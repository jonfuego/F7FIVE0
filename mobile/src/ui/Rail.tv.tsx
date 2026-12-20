import { ChevronRight } from "lucide-react-native";
import React from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { TVPressable } from "@/tv/TVPressable";
import { TV_CONTROL, TV_TYPE } from "@/tv/tvTheme";
import { Icon } from "./Icon";

interface RailProps {
  title: string;
  onSeeAll?: () => void;
  children: React.ReactNode;
}

/** TV variant of the titled shelf: a 32 sp title and a row of large focusable tiles. "See all" is the
 * last stop in the row (a pill the remote reaches by going right), not a tiny link in the corner. The
 * row has room above and below so a focused tile's ring and scale-up are never clipped. */
export function Rail({ title, onSeeAll, children }: RailProps): React.ReactElement {
  return (
    <View style={styles.wrap}>
      <Text style={styles.title} accessibilityRole="header">
        {title}
      </Text>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.row}>
        {children}
        {onSeeAll ? (
          <TVPressable
            onPress={onSeeAll}
            accessibilityRole="button"
            accessibilityLabel={`See all ${title}`}
            style={styles.more}
            focusStyle={styles.moreFocused}
          >
            <Text style={styles.moreText}>See all</Text>
            <Icon icon={ChevronRight} size={TV_CONTROL.iconGlyph} color={colors.text} />
          </TVPressable>
        ) : null}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { marginTop: spacing.lg },
  title: { fontFamily: fonts.display, fontSize: TV_TYPE.heading, letterSpacing: 1, color: colors.text, marginBottom: spacing.sm },
  row: { gap: spacing.lg, paddingVertical: spacing.md, paddingHorizontal: spacing.sm, alignItems: "flex-start" },
  more: {
    alignSelf: "center",
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    minHeight: TV_CONTROL.button,
    paddingHorizontal: spacing.lg,
    borderRadius: 999,
    backgroundColor: colors.surface,
  },
  moreFocused: { backgroundColor: colors.surfaceHi },
  moreText: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.button, color: colors.text },
});
