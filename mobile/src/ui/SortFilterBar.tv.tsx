import { ArrowDown, ArrowUp } from "lucide-react-native";
import React from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { TVPressable } from "@/tv/TVPressable";
import { chipStyles } from "./ChipBar.tv";
import { Icon } from "./Icon";
import type { FilterOption, SortDir, SortOption } from "./sortFilter";

interface SortFilterBarProps<T> {
  sorts: SortOption<T>[];
  filters?: FilterOption<T>[];
  sortKey: string;
  dir: SortDir;
  filterKey: string | null;
  onSortKey: (key: string) => void;
  onToggleDir: () => void;
  onFilterKey: (key: string | null) => void;
  filterLabel?: string;
}

/** TV variant of the sort and filter row: the same chips as the phone at 24 sp, each one a remote stop. */
export function SortFilterBar<T>({
  sorts,
  filters,
  sortKey,
  dir,
  filterKey,
  onSortKey,
  onToggleDir,
  onFilterKey,
  filterLabel,
}: SortFilterBarProps<T>): React.ReactElement {
  const chip = (key: string, label: string, on: boolean, a11y: string, onPress: () => void) => (
    <TVPressable
      key={key}
      accessibilityRole="button"
      accessibilityLabel={a11y}
      accessibilityState={{ selected: on }}
      onPress={onPress}
      style={[chipStyles.chip, on && chipStyles.on]}
      focusStyle={chipStyles.focused}
    >
      <Text style={[chipStyles.txt, on && chipStyles.txtOn]}>{label}</Text>
    </TVPressable>
  );
  return (
    <View style={styles.wrap}>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.row}>
        {filters && filters.length > 0 ? (
          <>
            <Text style={styles.lbl}>{(filterLabel ?? "Show").toUpperCase()}</Text>
            {chip("all", "All", filterKey == null, "Filter all", () => onFilterKey(null))}
            {filters.map((f) => chip(`f-${f.key}`, f.label, f.key === filterKey, `Filter ${f.label}`, () => onFilterKey(f.key === filterKey ? null : f.key)))}
          </>
        ) : null}
        <Text style={styles.lbl}>SORT</Text>
        {sorts.map((s) => chip(`s-${s.key}`, s.label, s.key === sortKey, `Sort by ${s.label}`, () => onSortKey(s.key)))}
        <TVPressable
          accessibilityRole="button"
          accessibilityLabel={dir === "asc" ? "Sort direction ascending" : "Sort direction descending"}
          onPress={onToggleDir}
          style={styles.dirBtn}
          focusStyle={chipStyles.focused}
        >
          <Icon icon={dir === "asc" ? ArrowUp : ArrowDown} size={28} color={colors.text} />
        </TVPressable>
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { paddingVertical: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.line },
  row: { gap: spacing.md, alignItems: "center", paddingHorizontal: spacing.sm, paddingVertical: spacing.xs },
  lbl: { fontFamily: fonts.mono, fontSize: 22, letterSpacing: 2, color: colors.textMuted },
  dirBtn: { width: 56, height: 56, borderRadius: 999, backgroundColor: colors.surface, alignItems: "center", justifyContent: "center" },
});
