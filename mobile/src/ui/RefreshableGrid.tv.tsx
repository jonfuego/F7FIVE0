import React from "react";
import { FlatList, ListRenderItem, StyleSheet } from "react-native";

import { spacing } from "@/state/theme";
import { TV_GRID_GAP } from "@/tv/layout";

interface RefreshableGridProps<T> {
  data: T[];
  renderItem: ListRenderItem<T>;
  keyExtractor: (item: T, index: number) => string;
  numColumns?: number;
  refreshing: boolean;
  onRefresh: () => void;
  ListHeaderComponent?: React.ComponentProps<typeof FlatList>["ListHeaderComponent"];
  listRef?: React.Ref<FlatList<T> | null>;
}

/** TV variant of the library grid: no pull-to-refresh (a touch gesture; the screens refetch when they
 * open), and the shared cell gap, so the focus ring and scale-up of a poster never touch its neighbour. */
export function RefreshableGrid<T>({
  data,
  renderItem,
  keyExtractor,
  numColumns = 1,
  ListHeaderComponent,
  listRef,
}: RefreshableGridProps<T>): React.ReactElement {
  return (
    <FlatList
      ref={listRef}
      key={`cols-${numColumns}`}
      data={data}
      renderItem={renderItem}
      keyExtractor={keyExtractor}
      numColumns={numColumns}
      columnWrapperStyle={numColumns > 1 ? styles.column : undefined}
      contentContainerStyle={styles.content}
      ListHeaderComponent={ListHeaderComponent}
      showsVerticalScrollIndicator={false}
      removeClippedSubviews={false}
    />
  );
}

const styles = StyleSheet.create({
  content: { paddingBottom: spacing.xxl * 2, paddingTop: spacing.md },
  column: { justifyContent: "flex-start", gap: TV_GRID_GAP },
});
