import React from "react";
import { StyleSheet, Text } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { TV_TYPE } from "@/tv/tvTheme";

/** TV variant of the page title: a small 20 sp label, flush with the overscan margin (the tab scene
 * already pads it). It names a stand-alone library page. A hub does not draw one: its selected chip
 * already says where you are, and a big heading over the chips only cost the grid a row. */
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
    fontSize: TV_TYPE.heading,
    lineHeight: Math.round(TV_TYPE.heading * 1.2),
    letterSpacing: 1,
    color: colors.text,
    paddingVertical: spacing.xs,
  },
});
