// The details panel: title, a meta line and the overview of the card the remote is on. It reads a store the
// cards write to, so moving along a row re-renders this panel and not the rows.
import React, { useSyncExternalStore } from "react";
import { StyleSheet, Text, View } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { TV_READING_MAX_WIDTH, TV_TYPE } from "./layout";
import { TV_HEIGHT } from "./tvTheme";
import type { InfoStore } from "./homeRows";

export const INFO_PANEL_HEIGHT = TV_HEIGHT.infoPanel;

export function TVInfoPanel({ store, fallbackTitle }: { store: InfoStore; fallbackTitle: string }): React.ReactElement {
  const info = useSyncExternalStore(store.subscribe, store.get);
  return (
    <View style={styles.panel} accessibilityLiveRegion="polite">
      <Text style={styles.title} numberOfLines={1}>
        {info?.title ?? fallbackTitle}
      </Text>
      {info?.meta ? (
        <Text style={styles.meta} numberOfLines={1}>
          {info.meta}
        </Text>
      ) : null}
      {info?.overview ? (
        <Text style={styles.overview} numberOfLines={2}>
          {info.overview}
        </Text>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  panel: { height: INFO_PANEL_HEIGHT, justifyContent: "flex-end", paddingBottom: spacing.sm, gap: spacing.xs },
  title: { fontFamily: fonts.display, fontSize: TV_TYPE.title, color: colors.text },
  meta: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.nav, color: colors.hiveText },
  overview: { fontFamily: fonts.ui, fontSize: TV_TYPE.body, color: colors.textMuted, maxWidth: TV_READING_MAX_WIDTH },
});
