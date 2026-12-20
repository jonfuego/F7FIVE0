import React from "react";
import { StyleSheet, Text } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { TV_TYPE } from "@/tv/layout";

/** TV variant of the page title: 56 sp, flush with the overscan margin (the tab scene already pads it). */
export function PageTitle({ children }: { children: string }): React.ReactElement {
  return (
    <Text style={styles.title} accessibilityRole="header" numberOfLines={1}>
      {children.toUpperCase()}
    </Text>
  );
}

const styles = StyleSheet.create({
  title: {
    fontFamily: fonts.display,
    fontSize: TV_TYPE.display,
    lineHeight: 62,
    letterSpacing: 1.8,
    color: colors.text,
    paddingTop: spacing.sm,
    paddingBottom: spacing.xs,
  },
});
