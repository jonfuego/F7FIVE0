// A music room's queue as a sheet. Presentational: rows, whether this member controls the room, and the
// actions. Titles are cleaned again here and only ever go into <Text> children. Controllers get Move up,
// Move down and Remove per row (the rules are `queueRowActions`); everyone else sees the list and nothing
// to press.
import React from "react";
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";

import { colors, fonts, MIN_TOUCH, radius, spacing } from "@/state/theme";
import { QUEUE_LABELS, formatTrackDuration } from "./roomLabels";
import { cleanTitle } from "./roomText";
import type { QueueItem } from "./rooms";
import { queueRowActions } from "./roomView";

export function RoomQueueSheet({
  visible,
  queue,
  editable,
  onClose,
  onRemove,
  onMove,
}: {
  visible: boolean;
  queue: readonly QueueItem[];
  editable: boolean;
  onClose: () => void;
  onRemove: (itemId: string) => void;
  onMove: (itemId: string, toIndex: number) => void;
}): React.ReactElement {
  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <View style={styles.backdrop}>
        <View style={styles.sheet} testID="room-queue-sheet">
          <View style={styles.header}>
            <Text style={styles.heading}>{QUEUE_LABELS.queue}</Text>
            <Pressable accessibilityRole="button" accessibilityLabel={QUEUE_LABELS.close} onPress={onClose} style={styles.btn}>
              <Text style={styles.btnTxt}>{QUEUE_LABELS.close}</Text>
            </Pressable>
          </View>
          <ScrollView>
            {queue.length === 0 ? <Text style={styles.muted}>{QUEUE_LABELS.empty}</Text> : null}
            {queue.map((q, i) => {
              const can = queueRowActions(queue, i, editable);
              return (
                <View key={q.id} style={styles.row} accessibilityState={{ selected: q.current }}>
                  <Text style={[styles.title, q.current && styles.current]} numberOfLines={2}>
                    {q.hidden ? QUEUE_LABELS.hidden : cleanTitle(q.title)}
                  </Text>
                  {q.hidden ? null : <Text style={styles.muted}>{formatTrackDuration(q.duration_ms)}</Text>}
                  {can.canMoveUp ? (
                    <Pressable accessibilityRole="button" accessibilityLabel={QUEUE_LABELS.moveUp} onPress={() => onMove(q.id, i - 1)} style={styles.btn}>
                      <Text style={styles.btnTxt}>{QUEUE_LABELS.moveUp}</Text>
                    </Pressable>
                  ) : null}
                  {can.canMoveDown ? (
                    <Pressable accessibilityRole="button" accessibilityLabel={QUEUE_LABELS.moveDown} onPress={() => onMove(q.id, i + 1)} style={styles.btn}>
                      <Text style={styles.btnTxt}>{QUEUE_LABELS.moveDown}</Text>
                    </Pressable>
                  ) : null}
                  {can.canRemove ? (
                    <Pressable accessibilityRole="button" accessibilityLabel={QUEUE_LABELS.remove} onPress={() => onRemove(q.id)} style={styles.btn}>
                      <Text style={styles.btnTxt}>{QUEUE_LABELS.remove}</Text>
                    </Pressable>
                  ) : null}
                </View>
              );
            })}
          </ScrollView>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(0,0,0,0.5)" },
  sheet: { maxHeight: "75%", padding: spacing.md, borderTopLeftRadius: radius.md, borderTopRightRadius: radius.md, backgroundColor: colors.surface },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: spacing.sm },
  heading: { color: colors.text, fontFamily: fonts.uiSemiBold },
  row: { flexDirection: "row", alignItems: "center", flexWrap: "wrap", gap: spacing.sm, paddingVertical: spacing.xs },
  title: { flex: 1, color: colors.textMuted, fontFamily: fonts.ui },
  current: { color: colors.text, fontFamily: fonts.uiSemiBold },
  muted: { color: colors.textMuted, fontFamily: fonts.ui },
  btn: { minHeight: MIN_TOUCH, paddingHorizontal: spacing.sm, justifyContent: "center" },
  btnTxt: { color: colors.text, fontFamily: fonts.uiSemiBold },
});
