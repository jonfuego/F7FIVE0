// The phone's chat sheet in the player (spec Range D): the room's messages, a text box, Delete on
// your own messages, and the reaction row. Presentational: VideoPlayer hands in the chat view and the
// actions. Names and bodies go into <Text> children only (newlines show as line breaks); nothing is
// ever a link, HTML or a web view.
import React, { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";

import { colors, fonts, MIN_TOUCH, radius, spacing } from "@/state/theme";
import { BODY_MAX_CHARS, cleanBody, REACTION_IDS, REACTIONS, type ChatView, type ReactionId } from "./roomChat";
import { CHAT_LABELS } from "./roomLabels";
import { cleanName } from "./roomText";

export type ChatSheetProps = {
  chat: ChatView;
  me: string;
  error: string | null;
  onSend: (text: string) => Promise<boolean>;
  onDelete: (messageId: string) => void;
  onReact: (emojiId: ReactionId) => void;
  onClose: () => void;
};

export function ReactionRow({
  onReact,
  big = false,
  Button = Pressable,
}: {
  onReact: (emojiId: ReactionId) => void;
  big?: boolean;
  Button?: React.ComponentType<React.ComponentProps<typeof Pressable> & { focusStyle?: unknown }>;
}): React.ReactElement {
  return (
    <View style={styles.reactions} accessibilityLabel={CHAT_LABELS.reactions}>
      {REACTION_IDS.map((id) => (
        <Button
          key={id}
          accessibilityRole="button"
          accessibilityLabel={id.replace("_", " ")}
          onPress={() => onReact(id)}
          style={[styles.reaction, big && styles.reactionTv]}
          focusStyle={styles.reactionFocus}
        >
          <Text style={[styles.glyph, big && styles.glyphTv]}>{REACTIONS[id]}</Text>
        </Button>
      ))}
    </View>
  );
}

/** Reactions on screen now, with who sent them (names cleaned). */
export function ReactionBurst({ chat, names, big = false }: { chat: ChatView; names: Map<string, string>; big?: boolean }): React.ReactElement | null {
  if (chat.reactions.length === 0) return null;
  return (
    <View style={styles.burst} pointerEvents="none">
      {chat.reactions.map((r) => (
        <View key={r.key} style={styles.burstItem} accessibilityLabel={`${cleanName(names.get(r.user_id))} ${r.emoji_id.replace("_", " ")}`}>
          <Text style={[styles.glyph, big && styles.glyphTv]}>{REACTIONS[r.emoji_id]}</Text>
          <Text style={[styles.burstName, big && styles.burstNameTv]} numberOfLines={1}>
            {cleanName(names.get(r.user_id))}
          </Text>
        </View>
      ))}
    </View>
  );
}

export function RoomChatSheet({ chat, me, error, onSend, onDelete, onReact, onClose }: ChatSheetProps): React.ReactElement {
  const [text, setText] = useState("");
  return (
    <View style={styles.sheet}>
      <View style={styles.header}>
        <Text style={styles.title}>{CHAT_LABELS.chat}</Text>
        <Pressable accessibilityRole="button" accessibilityLabel={CHAT_LABELS.close} onPress={onClose} style={styles.close}>
          <Text style={styles.closeTxt}>{CHAT_LABELS.close}</Text>
        </Pressable>
      </View>
      <ReactionRow onReact={onReact} />
      <ScrollView style={styles.list} contentContainerStyle={styles.listContent}>
        {chat.messages.length === 0 ? <Text style={styles.muted}>{CHAT_LABELS.empty}</Text> : null}
        {chat.messages.map((m) => (
          <View key={m.seq} style={styles.msg}>
            <Text style={styles.name} numberOfLines={1}>
              {cleanName(m.display_name)}
            </Text>
            {m.deleted ? (
              <Text style={styles.deleted}>{CHAT_LABELS.deleted}</Text>
            ) : (
              <Text style={styles.body}>{cleanBody(m.body)}</Text>
            )}
            {m.user_id === me && !m.deleted ? (
              <Pressable accessibilityRole="button" accessibilityLabel={CHAT_LABELS.delete} onPress={() => onDelete(m.id)} style={styles.del}>
                <Text style={styles.delTxt}>{CHAT_LABELS.delete}</Text>
              </Pressable>
            ) : null}
          </View>
        ))}
      </ScrollView>
      {error ? <Text style={styles.error}>{error}</Text> : null}
      <View style={styles.compose}>
        <TextInput
          accessibilityLabel={CHAT_LABELS.message}
          value={text}
          onChangeText={setText}
          multiline
          maxLength={BODY_MAX_CHARS * 2}
          placeholder={CHAT_LABELS.message}
          placeholderTextColor={colors.textMuted}
          style={styles.input}
        />
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={CHAT_LABELS.send}
          onPress={() => void onSend(text).then((ok) => ok && setText(""))}
          style={styles.send}
        >
          <Text style={styles.sendTxt}>{CHAT_LABELS.send}</Text>
        </Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  sheet: { maxHeight: "75%", backgroundColor: colors.surface, borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg, padding: spacing.md, gap: spacing.sm },
  header: { flexDirection: "row", alignItems: "center" },
  title: { flex: 1, color: colors.text, fontFamily: fonts.uiSemiBold, fontSize: 16 },
  close: { minHeight: MIN_TOUCH, justifyContent: "center", paddingHorizontal: spacing.md },
  closeTxt: { color: colors.text, fontFamily: fonts.uiSemiBold },
  list: { flexGrow: 0 },
  listContent: { gap: spacing.sm, paddingVertical: spacing.sm },
  msg: { gap: 2 },
  name: { color: colors.textMuted, fontFamily: fonts.mono, fontSize: 11 },
  body: { color: colors.text, fontFamily: fonts.ui, fontSize: 14 },
  deleted: { color: colors.textMuted, fontStyle: "italic", fontSize: 14 },
  muted: { color: colors.textMuted },
  del: { alignSelf: "flex-start", paddingVertical: 2 },
  delTxt: { color: colors.textMuted, fontSize: 12 },
  error: { color: colors.danger ?? colors.text },
  compose: { flexDirection: "row", alignItems: "flex-end", gap: spacing.sm },
  input: { flex: 1, minHeight: MIN_TOUCH, maxHeight: 120, color: colors.text, backgroundColor: colors.surfaceHi, borderRadius: radius.md, paddingHorizontal: spacing.sm },
  send: { minHeight: MIN_TOUCH, justifyContent: "center", paddingHorizontal: spacing.md, borderRadius: radius.md, backgroundColor: colors.accent },
  sendTxt: { color: colors.onHive, fontFamily: fonts.uiSemiBold },
  reactions: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  reaction: { minWidth: MIN_TOUCH, minHeight: MIN_TOUCH, alignItems: "center", justifyContent: "center", borderRadius: 999 },
  reactionTv: { minWidth: 56, minHeight: 56 },
  reactionFocus: { backgroundColor: colors.surfaceHi },
  glyph: { fontSize: 22 },
  glyphTv: { fontSize: 30 },
  burst: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  burstItem: { flexDirection: "row", alignItems: "center", gap: spacing.xs, paddingHorizontal: spacing.sm, borderRadius: 999, backgroundColor: "rgba(0,0,0,0.55)" },
  burstName: { color: "#fff", fontFamily: fonts.uiSemiBold, fontSize: 12, maxWidth: 120 },
  burstNameTv: { fontSize: 16, maxWidth: 200 },
});
