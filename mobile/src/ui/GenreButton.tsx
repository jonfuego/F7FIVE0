import React, { useState } from "react";
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";

import { colors, radius, spacing } from "@/state/theme";
import { chipStyles } from "./ChipBar";
import { ALL_GENRES, genreButtonLabel, genreOptions } from "./genreFilter";

interface Props {
  /** The genres in the library (any order, repeats allowed). */
  genres: readonly string[];
  /** The picked genre key, or ALL_GENRES. */
  value: string;
  onChange: (key: string) => void;
}

/** One "Genre" chip that opens a sheet of genre chips, in place of a row of twenty or more. Picking one
 * closes the sheet; the chip then reads "Genre: Action". */
export function GenreButton({ genres, value, onChange }: Props): React.ReactElement {
  const [open, setOpen] = useState(false);
  const on = value !== ALL_GENRES;
  return (
    <View style={styles.wrap}>
      <Pressable
        onPress={() => setOpen(true)}
        hitSlop={4}
        accessibilityRole="button"
        accessibilityLabel={genreButtonLabel(value)}
        accessibilityState={{ expanded: open }}
        style={({ pressed, focused }) => [
          chipStyles.chip,
          styles.button,
          on && chipStyles.on,
          focused && chipStyles.focused,
          pressed && !on && chipStyles.pressed,
        ]}
      >
        <Text style={[chipStyles.txt, on && chipStyles.txtOn]}>{genreButtonLabel(value)}</Text>
      </Pressable>
      <Modal visible={open} transparent animationType="fade" onRequestClose={() => setOpen(false)}>
        <Pressable style={styles.backdrop} onPress={() => setOpen(false)} accessibilityLabel="Close genres">
          <Pressable style={styles.sheet} onPress={() => undefined}>
            <ScrollView contentContainerStyle={styles.chips}>
              {genreOptions(genres).map((o) => {
                const picked = o.key === value;
                return (
                  <Pressable
                    key={o.key}
                    hitSlop={4}
                    accessibilityRole="button"
                    accessibilityLabel={o.label}
                    accessibilityState={{ selected: picked }}
                    onPress={() => {
                      onChange(o.key);
                      setOpen(false);
                    }}
                    style={({ pressed, focused }) => [
                      chipStyles.chip,
                      picked && chipStyles.on,
                      focused && chipStyles.focused,
                      pressed && !picked && chipStyles.pressed,
                    ]}
                  >
                    <Text style={[chipStyles.txt, picked && chipStyles.txtOn]}>{o.label}</Text>
                  </Pressable>
                );
              })}
            </ScrollView>
          </Pressable>
        </Pressable>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { paddingVertical: spacing.sm, flexDirection: "row" },
  button: { alignSelf: "flex-start" },
  backdrop: { flex: 1, backgroundColor: "rgba(0,0,0,0.6)", justifyContent: "flex-end" },
  sheet: {
    maxHeight: "70%",
    backgroundColor: colors.surface,
    borderTopLeftRadius: radius.lg,
    borderTopRightRadius: radius.lg,
    padding: spacing.lg,
  },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 8, paddingBottom: spacing.lg },
});
