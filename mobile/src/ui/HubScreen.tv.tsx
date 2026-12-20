import React from "react";
import { StyleSheet, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { colors, spacing } from "@/state/theme";
import { FilterPanel, FilterPanelProvider, FilterSortButton, filterPanelBackLayer, useFilterPanel } from "@/tv/FilterPanel";
import { TVFocusZone } from "@/tv/TVFocusZone";
import { useTVBack } from "@/tv/useTVBack";
import { ChipBar, type ChipOption } from "./ChipBar.tv";

export interface HubSection extends ChipOption {
  title: string;
  render: (select: (key: string) => void) => React.ReactNode;
}

interface HubScreenProps {
  selected: string;
  onSelect: (key: string) => void;
  sections: HubSection[];
  header: React.ReactNode;
}

/** TV variant of the Music and Movies and Shows hub. ONE row of controls sits above the grid: the type
 * selector (a chip per section, the current one pre-focused) and, at the right, a "Filter & sort" button
 * for the section's genre, status and sort rows, which open in a side panel instead of taking three rows
 * of the screen. The whole body is one focus zone (Down from the chips enters the rails or grid on the
 * item last used). Back closes the panel first, then goes up one level to the hub's first view (All)
 * before it leaves the hub. */
export function HubScreen({ selected, onSelect, sections, header }: HubScreenProps): React.ReactElement {
  const current = sections.find((s) => s.key === selected) ?? sections[0];
  const first = sections[0];
  const panel = useFilterPanel();
  useTVBack([
    filterPanelBackLayer(panel),
    { name: "hub-landing", active: current.key !== first.key, close: () => onSelect(first.key) },
  ]);
  return (
    <FilterPanelProvider panel={panel}>
      <SafeAreaView style={styles.safe} edges={["left", "right"]}>
        {header}
        <View style={styles.bar}>
          <ChipBar
            options={sections.map(({ key, label }) => ({ key, label }))}
            value={current.key}
            onChange={onSelect}
            preferredKey={current.key}
            divider={false}
            style={styles.types}
          />
          <FilterSortButton panel={panel} />
        </View>
        <TVFocusZone style={styles.body}>
          <View style={styles.body}>{current.render(onSelect)}</View>
        </TVFocusZone>
        <FilterPanel panel={panel} />
      </SafeAreaView>
    </FilterPanelProvider>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  bar: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  types: { flex: 1, minWidth: 0 },
  body: { flex: 1 },
});
