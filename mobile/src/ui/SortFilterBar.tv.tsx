import { ArrowDown, ArrowUp } from "lucide-react-native";
import React from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { useFilterPanelSlot } from "@/tv/filterPanelContext";
import { TVPressable } from "@/tv/TVPressable";
import { TV_CONTROL, TV_TYPE } from "@/tv/tvTheme";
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

/** TV variant of the sort and filter row. Inside a hub or library page it is not drawn: its rows go to the Filter & sort panel. Without one, the same chips as the phone at 14 sp, each a remote stop. */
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
}: SortFilterBarProps<T>): React.ReactElement | null {
  const hasFilters = !!filters && filters.length > 0;
  const statusInPanel = useFilterPanelSlot(
    "status",
    hasFilters
      ? {
          slot: "status",
          title: filterLabel ?? "Show",
          options: [{ key: "all", label: "All" }, ...(filters ?? []).map((f) => ({ key: f.key, label: f.label }))],
          value: filterKey ?? "all",
          onSelect: (key) => onFilterKey(key === "all" ? null : key),
        }
      : null,
  );
  const sortInPanel = useFilterPanelSlot("sort", {
    slot: "sort",
    title: "Sort by",
    options: sorts.map((s) => ({ key: s.key, label: s.label })),
    value: sortKey,
    onSelect: onSortKey,
    dir,
    onToggleDir,
  });
  // Inside a hub or library page the Filter & sort panel owns these rows; the screen draws none.
  if (sortInPanel || statusInPanel) return null;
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
          <Icon icon={dir === "asc" ? ArrowUp : ArrowDown} size={TV_CONTROL.iconGlyph} color={colors.text} />
        </TVPressable>
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { paddingVertical: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.line },
  row: { gap: spacing.md, alignItems: "center", paddingHorizontal: spacing.sm, paddingVertical: spacing.xs },
  lbl: { fontFamily: fonts.mono, fontSize: TV_TYPE.caption, letterSpacing: 2, color: colors.textMuted },
  dirBtn: { width: TV_CONTROL.chip, height: TV_CONTROL.chip, borderRadius: 999, backgroundColor: colors.surface, alignItems: "center", justifyContent: "center" },
});
