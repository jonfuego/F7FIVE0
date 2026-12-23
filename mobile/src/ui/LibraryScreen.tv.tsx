import React from "react";
import { StyleSheet, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { colors, spacing } from "@/state/theme";
import { FilterPanel, FilterPanelProvider, FilterSortButton, filterPanelBackLayer, useFilterPanel } from "@/tv/FilterPanel";
import { useTVBack } from "@/tv/useTVBack";
import { MarqueeHeader } from "./MarqueeHeader";
import { PageTitle } from "./PageTitle";

interface LibraryScreenProps {
  title: string;
  children: React.ReactNode;
}

/** TV variant of the stand-alone library page: ONE control row (the small title and, at the right, the
 * "Filter & sort" button for the page's genre, status and sort rows), then the body. The tab scene
 * supplies the overscan margins, so the body adds no side padding of its own. Back closes the panel. */
export function LibraryScreen({ title, children }: LibraryScreenProps): React.ReactElement {
  const panel = useFilterPanel();
  useTVBack([filterPanelBackLayer(panel)]);
  return (
    <FilterPanelProvider panel={panel}>
      <SafeAreaView style={styles.safe} edges={["left", "right"]}>
        <MarqueeHeader />
        <View style={styles.bar}>
          <PageTitle>{title}</PageTitle>
          <FilterSortButton panel={panel} />
        </View>
        <View style={styles.body}>{children}</View>
        <FilterPanel panel={panel} />
      </SafeAreaView>
    </FilterPanelProvider>
  );
}

/** Body padding shared by library content embedded in a hub: none on TV (see above). */
export const libraryBody = StyleSheet.create({
  pad: { flex: 1 },
});

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  bar: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.md },
  body: { flex: 1 },
});
