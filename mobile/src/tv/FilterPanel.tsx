// The TV's one-button replacement for the genre, status and sort rows: a "Filter & sort" button that sits in
// the library's single control row, and a side panel (320 dp, full height, on the right) it opens. The
// panel is built from whatever rows the screen under it handed to the store (filterPanelModel.ts).
// Back closes it. While it is open the remote cannot leave it. TV code only.
import { ArrowDown, ArrowUp, SlidersHorizontal } from "lucide-react-native";
import React, { useRef, useState, useSyncExternalStore } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { colors, fonts, radius, spacing } from "@/state/theme";
import { chipStyles } from "@/ui/ChipBar.tv";
import { Icon } from "@/ui/Icon";
import { createPanelStore, filterButtonLabel, FILTER_BUTTON_LABEL, type PanelGroup, type PanelStore } from "./filterPanelModel";
import { FilterPanelContext } from "./filterPanelContext";
import { TVFocusZone } from "./TVFocusZone";
import { TVPressable } from "./TVPressable";
import { TV_CONTROL, TV_TYPE, TV_WIDTH } from "./tvTheme";

const useGroups = (store: PanelStore): readonly PanelGroup[] => useSyncExternalStore(store.subscribe, store.groups);

export interface FilterPanelState {
  store: PanelStore;
  open: boolean;
  setOpen: (open: boolean) => void;
  /** True for the render after the panel closes, so the button takes the remote back. */
  returnFocus: boolean;
}

/** One store and the open flag for a hub or library page. Registers Back so it closes the panel first. */
export function useFilterPanel(): FilterPanelState {
  const storeRef = useRef<PanelStore | null>(null);
  if (storeRef.current === null) storeRef.current = createPanelStore();
  const [open, setOpenState] = useState(false);
  const [returnFocus, setReturnFocus] = useState(false);
  const setOpen = (next: boolean): void => {
    setReturnFocus(!next);
    setOpenState(next);
  };
  return { store: storeRef.current, open, setOpen, returnFocus };
}

/** The back layer for the panel: innermost, so it closes before anything under it. */
export function filterPanelBackLayer(p: FilterPanelState): { name: string; active: boolean; close: () => void } {
  return { name: "filter-panel", active: p.open, close: () => p.setOpen(false) };
}

export function FilterPanelProvider({ panel, children }: { panel: FilterPanelState; children: React.ReactNode }): React.ReactElement {
  return <FilterPanelContext.Provider value={panel.store}>{children}</FilterPanelContext.Provider>;
}

/** The control row's right-hand button. Not drawn while the screen under the hub has nothing to filter. */
export function FilterSortButton({ panel }: { panel: FilterPanelState }): React.ReactElement | null {
  const groups = useGroups(panel.store);
  if (groups.length === 0) return null;
  const label = filterButtonLabel(groups);
  return (
    <TVPressable
      onPress={() => panel.setOpen(true)}
      hasTVPreferredFocus={panel.returnFocus}
      accessibilityRole="button"
      accessibilityLabel={label}
      style={styles.button}
      focusStyle={chipStyles.focused}
    >
      <Icon icon={SlidersHorizontal} size={TV_CONTROL.navIcon} color={colors.text} />
      <Text style={styles.buttonText} numberOfLines={1}>
        {label}
      </Text>
    </TVPressable>
  );
}

/** The side panel. Rows are chips that wrap; selecting one applies it straight away. */
export function FilterPanel({ panel }: { panel: FilterPanelState }): React.ReactElement | null {
  const groups = useGroups(panel.store);
  if (!panel.open) return null;
  return (
    <View style={styles.backdrop} accessibilityViewIsModal>
      <TVFocusZone trap={["up", "down", "left", "right"]} style={styles.panel}>
        <Text style={styles.title} accessibilityRole="header">
          {FILTER_BUTTON_LABEL}
        </Text>
        <ScrollView showsVerticalScrollIndicator={false} contentContainerStyle={styles.groups}>
          {groups.map((g, gi) => (
            <View key={g.slot} style={styles.group}>
              <Text style={styles.groupTitle}>{g.title.toUpperCase()}</Text>
              <View style={styles.options}>
                {g.options.map((o) => {
                  const on = o.key === g.value;
                  return (
                    <TVPressable
                      key={o.key}
                      hasTVPreferredFocus={gi === 0 && on}
                      onPress={() => g.onSelect(o.key)}
                      accessibilityRole="button"
                      accessibilityLabel={`${g.title} ${o.label}`}
                      accessibilityState={{ selected: on }}
                      style={[chipStyles.chip, on && chipStyles.on]}
                      focusStyle={chipStyles.focused}
                    >
                      <Text style={[chipStyles.txt, on && chipStyles.txtOn]}>{o.label}</Text>
                    </TVPressable>
                  );
                })}
                {g.onToggleDir ? (
                  <TVPressable
                    onPress={g.onToggleDir}
                    accessibilityRole="button"
                    accessibilityLabel={g.dir === "asc" ? "Sort direction ascending" : "Sort direction descending"}
                    style={[chipStyles.chip, styles.dir]}
                    focusStyle={chipStyles.focused}
                  >
                    <Icon icon={g.dir === "asc" ? ArrowUp : ArrowDown} size={TV_CONTROL.navIcon} color={colors.text} />
                    <Text style={chipStyles.txt}>{g.dir === "asc" ? "Ascending" : "Descending"}</Text>
                  </TVPressable>
                ) : null}
              </View>
            </View>
          ))}
        </ScrollView>
        <TVPressable
          onPress={() => panel.setOpen(false)}
          accessibilityRole="button"
          accessibilityLabel="Done"
          style={styles.done}
          focusStyle={styles.doneFocused}
        >
          <Text style={styles.doneText}>Done</Text>
        </TVPressable>
      </TVFocusZone>
    </View>
  );
}

const styles = StyleSheet.create({
  button: {
    flexShrink: 0,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    minHeight: TV_CONTROL.chip,
    paddingHorizontal: spacing.md,
    borderRadius: 999,
    backgroundColor: colors.surface,
  },
  buttonText: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.body, color: colors.text },
  backdrop: { ...StyleSheet.absoluteFillObject, backgroundColor: "rgba(0,0,0,0.55)", alignItems: "flex-end" },
  panel: {
    flex: 0,
    height: "100%",
    width: TV_WIDTH.filterPanel,
    padding: spacing.lg,
    backgroundColor: colors.bg2,
    borderLeftWidth: StyleSheet.hairlineWidth,
    borderLeftColor: colors.line,
  },
  title: { fontFamily: fonts.display, fontSize: TV_TYPE.heading, color: colors.text, marginBottom: spacing.sm },
  groups: { gap: spacing.md, paddingVertical: spacing.xs },
  group: { gap: spacing.xs },
  groupTitle: { fontFamily: fonts.mono, fontSize: TV_TYPE.caption, letterSpacing: 1, color: colors.textMuted },
  options: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, padding: spacing.xs },
  dir: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  done: {
    alignSelf: "stretch",
    alignItems: "center",
    justifyContent: "center",
    minHeight: TV_CONTROL.button,
    marginTop: spacing.sm,
    borderRadius: radius.pill,
    backgroundColor: colors.accent,
  },
  doneFocused: { backgroundColor: colors.hiveHover },
  doneText: { fontFamily: fonts.uiBold, fontSize: TV_TYPE.button, color: colors.onHive },
});
