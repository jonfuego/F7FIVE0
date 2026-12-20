import React from "react";
import { StyleSheet, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { colors } from "@/state/theme";
import { TVFocusZone } from "@/tv/TVFocusZone";
import { useTVBack } from "@/tv/useTVBack";
import { ChipBar, type ChipOption } from "./ChipBar.tv";
import { PageTitle } from "./PageTitle";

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

/** TV variant of the Music and Movies & Shows hub. The same chips and the same sections, but the chip
 * row is a remote stop with the selected chip pre-focused, the whole body is one focus zone (Down from
 * the chips enters the rails or grid on the item last used), and Back from a grid or list goes up one
 * level to the hub's first view (All) before it leaves the hub. */
export function HubScreen({ selected, onSelect, sections, header }: HubScreenProps): React.ReactElement {
  const current = sections.find((s) => s.key === selected) ?? sections[0];
  const first = sections[0];
  useTVBack([
    { name: "hub-landing", active: current.key !== first.key, close: () => onSelect(first.key) },
  ]);
  return (
    <SafeAreaView style={styles.safe} edges={["left", "right"]}>
      {header}
      <PageTitle>{current.title}</PageTitle>
      <ChipBar
        label="Browse"
        options={sections.map(({ key, label }) => ({ key, label }))}
        value={current.key}
        onChange={onSelect}
        preferredKey={current.key}
      />
      <TVFocusZone style={styles.body}>
        <View style={styles.body}>{current.render(onSelect)}</View>
      </TVFocusZone>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  body: { flex: 1 },
});
