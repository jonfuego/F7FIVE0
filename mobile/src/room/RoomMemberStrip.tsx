// The members of the room in one row: names, a host mark and the buffering / away status (spec 11's
// status icons, drawn as short labels). Read-only; used by the TV player and the phone's room bar.
import React from "react";
import { StyleSheet, Text, View } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { STATUS_LABEL } from "./roomView";
import { LABELS, memberStrip } from "./roomLabels";
import type { RoomSnapshot } from "./rooms";

export function RoomMemberStrip({
  snapshot,
  size = "phone",
}: {
  snapshot: Pick<RoomSnapshot, "members">;
  size?: "phone" | "tv";
}): React.ReactElement {
  const items = memberStrip(snapshot);
  const big = size === "tv";
  return (
    <View style={styles.strip}>
      {items.map((m) => (
        <View key={m.key} style={styles.item} accessibilityLabel={m.a11y}>
          <Text style={[styles.name, big && styles.nameTv]} numberOfLines={1}>
            {m.name}
          </Text>
          {m.host ? <Text style={[styles.tag, big && styles.tagTv]}>{LABELS.host}</Text> : null}
          {m.status ? <Text style={[styles.status, big && styles.tagTv]}>{STATUS_LABEL[m.status]}</Text> : null}
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  strip: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  item: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.xs,
    paddingHorizontal: spacing.sm,
    paddingVertical: spacing.xs,
    borderRadius: 999,
    backgroundColor: "rgba(0,0,0,0.55)",
  },
  name: { color: "#fff", fontFamily: fonts.uiSemiBold, fontSize: 13, maxWidth: 160 },
  nameTv: { fontSize: 18, maxWidth: 240 },
  tag: { color: colors.accent, fontFamily: fonts.mono, fontSize: 11 },
  tagTv: { fontSize: 14 },
  status: { color: colors.textMuted, fontFamily: fonts.mono, fontSize: 11 },
});
