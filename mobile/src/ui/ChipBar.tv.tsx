import React, { useEffect, useRef } from "react";
import { ScrollView, StyleSheet, Text, View, type StyleProp, type ViewStyle } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { useFilterPanelSlot } from "@/tv/filterPanelContext";
import { TVPressable } from "@/tv/TVPressable";
import { TV_CONTROL, TV_TYPE } from "@/tv/tvTheme";

export interface ChipOption {
  key: string;
  label: string;
}

interface ChipBarProps {
  label?: string;
  options: ChipOption[];
  value: string | null;
  onChange: (key: string) => void;
  divider?: boolean;
  /** TV: the chip that takes the remote's focus when the screen opens (defaults to none). */
  preferredKey?: string;
  style?: StyleProp<ViewStyle>;
}

/** TV variant of the chip row: 14 sp pills the remote can land on, a ring on focus, and the selected
 * chip filled. Left and Right walk the chips; the row scrolls to keep the focused one in view.
 *
 * A row with a `label` (the movie Genre row) is a filter: inside a hub or library page it is handed to
 * the Filter & sort panel and draws nothing here. A row without a label (the hub's type selector, a
 * show's seasons) is navigation and stays on screen. */
export function ChipBar({ label, options, value, onChange, divider = true, preferredKey, style }: ChipBarProps): React.ReactElement | null {
  const scrollRef = useRef<ScrollView>(null);
  const xs = useRef(new Map<string, number>());
  const inPanel = useFilterPanelSlot("genre", label ? { slot: "genre", title: label, options, value, onSelect: onChange } : undefined);
  const scrollToSelected = () => {
    const x = value != null ? xs.current.get(value) : undefined;
    if (x != null) scrollRef.current?.scrollTo({ x: Math.max(0, x - 48), animated: true });
  };
  useEffect(scrollToSelected, [value]);
  if (inPanel) return null;
  return (
    <View style={[styles.wrap, divider && styles.divider, style]}>
      {label ? <Text style={styles.lbl}>{label.toUpperCase()}</Text> : null}
      <ScrollView ref={scrollRef} horizontal showsHorizontalScrollIndicator={false} style={styles.scroll} contentContainerStyle={styles.row}>
        {options.map((o) => {
          const on = o.key === value;
          return (
            <TVPressable
              key={o.key}
              onLayout={(e) => {
                xs.current.set(o.key, e.nativeEvent.layout.x);
                if (o.key === value) scrollToSelected();
              }}
              onPress={() => onChange(o.key)}
              hasTVPreferredFocus={preferredKey === o.key}
              accessibilityRole="button"
              accessibilityLabel={o.label}
              accessibilityState={{ selected: on }}
              style={[chipStyles.chip, on && chipStyles.on]}
              focusStyle={chipStyles.focused}
            >
              <Text style={[chipStyles.txt, on && chipStyles.txtOn]}>{o.label}</Text>
            </TVPressable>
          );
        })}
      </ScrollView>
    </View>
  );
}

/** Chip look shared with SortFilterBar (TV sizes). */
export const chipStyles = StyleSheet.create({
  chip: {
    minHeight: TV_CONTROL.chip,
    paddingHorizontal: spacing.md,
    borderRadius: 999,
    backgroundColor: colors.surface,
    justifyContent: "center",
  },
  on: { backgroundColor: colors.accent },
  focused: { backgroundColor: colors.surfaceHi },
  pressed: { backgroundColor: colors.surfaceHi },
  txt: { fontFamily: fonts.uiMedium, fontSize: TV_TYPE.body, color: colors.ink2 },
  txtOn: { fontFamily: fonts.uiSemiBold, color: colors.onHive },
});

const styles = StyleSheet.create({
  wrap: { flexDirection: "row", alignItems: "center", paddingVertical: spacing.xs },
  scroll: { flex: 1 },
  divider: { borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.line },
  row: { alignItems: "center", gap: spacing.sm, paddingHorizontal: spacing.sm, paddingVertical: spacing.xs },
  lbl: { fontFamily: fonts.mono, fontSize: TV_TYPE.caption, letterSpacing: 1, color: colors.textMuted, marginRight: spacing.sm },
});
