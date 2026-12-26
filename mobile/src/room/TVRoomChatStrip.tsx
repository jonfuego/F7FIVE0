// The TV's chat strip in the player (Q7: read-only): the last 3 messages and a focusable reaction
// row, no typing. Names and bodies go into <Text> children only.
import React from "react";
import { StyleSheet, Text, View } from "react-native";

import { fonts, spacing } from "@/state/theme";
import { TVPressable } from "@/tv/TVPressable";
import { cleanBody, type ChatView, type ReactionId } from "./roomChat";
import { ReactionBurst, ReactionRow } from "./RoomChatSheet";
import { CHAT_LABELS, tvChatLines } from "./roomLabels";
import { cleanName } from "./roomText";

export function TVRoomChatStrip({
  chat,
  names,
  onReact,
}: {
  chat: ChatView;
  names: Map<string, string>;
  onReact: (emojiId: ReactionId) => void;
}): React.ReactElement {
  const lines = tvChatLines(chat);
  return (
    <View style={styles.strip}>
      {lines.map((m) => (
        <View key={m.seq} style={styles.line}>
          <Text style={styles.name} numberOfLines={1}>
            {cleanName(m.display_name)}
          </Text>
          <Text style={m.deleted ? styles.deleted : styles.body} numberOfLines={2}>
            {m.deleted ? CHAT_LABELS.deleted : cleanBody(m.body)}
          </Text>
        </View>
      ))}
      <ReactionBurst chat={chat} names={names} big />
      <ReactionRow onReact={onReact} big Button={TVPressable as never} />
    </View>
  );
}

const styles = StyleSheet.create({
  strip: { gap: spacing.xs, padding: spacing.sm, borderRadius: 12, backgroundColor: "rgba(0,0,0,0.55)" },
  line: { flexDirection: "row", gap: spacing.sm, alignItems: "flex-start" },
  name: { color: "#ddd", fontFamily: fonts.uiSemiBold, fontSize: 16, maxWidth: 200 },
  body: { flex: 1, color: "#fff", fontFamily: fonts.ui, fontSize: 18 },
  deleted: { flex: 1, color: "#aaa", fontStyle: "italic", fontSize: 18 },
});
