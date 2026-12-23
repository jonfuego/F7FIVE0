import React from "react";
import { StyleSheet, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { colors, fonts, spacing } from "@/state/theme";
import { TV_TYPE } from "@/tv/layout";

interface ScreenProps {
  title?: string;
  right?: React.ReactNode;
  children: React.ReactNode;
  padded?: boolean;
}

/** TV variant of the standard screen chrome: a 28 sp title and a body that fills the width the tab
 * scene leaves inside the overscan margins (so `padded` adds nothing here). */
export function Screen({ title, right, children }: ScreenProps): React.ReactElement {
  return (
    <SafeAreaView style={styles.safe} edges={["left", "right"]}>
      {title ? (
        <View style={styles.header}>
          <Text style={styles.title} numberOfLines={1} accessibilityRole="header">
            {title}
          </Text>
          {right ? <View>{right}</View> : null}
        </View>
      ) : null}
      <View style={styles.body}>{children}</View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  header: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingTop: spacing.sm,
    paddingBottom: spacing.md,
  },
  title: { fontFamily: fonts.display, fontSize: TV_TYPE.title, color: colors.text, flexShrink: 1 },
  body: { flex: 1 },
});
