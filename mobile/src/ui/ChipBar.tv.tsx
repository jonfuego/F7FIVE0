import React, { useEffect, useRef } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { TVPressable } from "@/tv/TVPressable";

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
}

/** TV variant of the chip row: 24 sp pills the remote can land on, a ring on focus, and the selected
 * chip filled. Left and Right walk the chips; the row scrolls to keep the focused one in view. */
export function ChipBar({ label, options, value, onChange, divider = true, preferredKey }: ChipBarProps): React.ReactElement {
  const scrollRef = useRef<ScrollView>(null);
  const xs = useRef(new Map<string, number>());
  const scrollToSelected = () => {
    const x = value != null ? xs.current.get(value) : undefined;
    if (x != null) scrollRef.current?.scrollTo({ x: Math.max(0, x - 96), animated: true });
  };
  useEffect(scrollToSelected, [value]);
  return (
    <View style={[styles.wrap, divider && styles.divider]}>
      <ScrollView ref={scrollRef} horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.row}>
        {label ? <Text style={styles.lbl}>{label.toUpperCase()}</Text> : null}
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
    minHeight: 56,
    paddingHorizontal: 24,
    borderRadius: 999,
    backgroundColor: colors.surface,
    justifyContent: "center",
  },
  on: { backgroundColor: colors.accent },
  focused: { backgroundColor: colors.surfaceHi },
  pressed: { backgroundColor: colors.surfaceHi },
  txt: { fontFamily: fonts.uiMedium, fontSize: 24, color: colors.ink2 },
  txtOn: { fontFamily: fonts.uiSemiBold, color: colors.onHive },
});

const styles = StyleSheet.create({
  wrap: { paddingVertical: spacing.sm },
  divider: { borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.line },
  row: { alignItems: "center", gap: spacing.md, paddingHorizontal: spacing.sm, paddingVertical: spacing.xs },
  lbl: { fontFamily: fonts.mono, fontSize: 22, letterSpacing: 2, color: colors.textMuted, marginRight: spacing.sm },
});
