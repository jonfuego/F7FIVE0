import { useQuery } from "@tanstack/react-query";
import { useLocalSearchParams, useRouter } from "expo-router";
import React, { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";

import { useRoom } from "@/room/RoomContext";
import { errorLabel } from "@/room/roomErrors";
import { LABELS } from "@/room/roomLabels";
import { cleanName } from "@/room/roomText";
import { colors, fonts, MIN_TOUCH, radius, spacing } from "@/state/theme";
import { BackButton } from "@/ui/BackButton";
import { Screen } from "@/ui/Screen";

/** Start a room for one title: pick who to invite, then Watch together opens the player. */
export default function NewRoomScreen(): React.ReactElement {
  const { mediaFileId, tracks } = useLocalSearchParams<{ mediaFileId: string; tracks?: string }>();
  const trackIds = tracks ? String(tracks).split(",").filter(Boolean) : [];
  const music = trackIds.length > 0;
  const title = music ? LABELS.listenTogether : LABELS.watchTogether;
  const { api, actions } = useRoom();
  const router = useRouter();
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const people = useQuery({
    queryKey: ["room-people", mediaFileId],
    queryFn: () => api!.people(String(mediaFileId)),
    enabled: !!api && !!mediaFileId,
  });

  const start = async () => {
    if (!actions || !mediaFileId) return;
    setBusy(true);
    setError(null);
    try {
      if (music) {
        // The room's audio plays in place (RoomMusicLayer): nothing to open.
        await actions.createMusic(trackIds, { inviteUserIds: picked });
        router.back();
        return;
      }
      const snap = await actions.create(String(mediaFileId), { inviteUserIds: picked });
      router.replace(`/watch/${snap.state.media_file_id}`);
    } catch (e) {
      setError(errorLabel(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen title={title} right={<BackButton fallback="/" />}>
      <ScrollView contentContainerStyle={styles.content}>
        <Text style={styles.section}>{LABELS.invite}</Text>
        {(people.data ?? []).map((p) => {
          const on = picked.includes(p.id);
          return (
            <Pressable
              key={p.id}
              accessibilityRole="checkbox"
              accessibilityState={{ checked: on }}
              accessibilityLabel={cleanName(p.display_name)}
              onPress={() => setPicked((cur) => (on ? cur.filter((x) => x !== p.id) : [...cur, p.id]))}
              style={[styles.row, on && styles.rowOn]}
            >
              <Text style={styles.name}>{cleanName(p.display_name)}</Text>
            </Pressable>
          );
        })}
        {error ? <Text style={styles.error}>{error}</Text> : null}
        <View style={styles.actions}>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={title}
            disabled={busy || !actions}
            onPress={() => void start()}
            style={[styles.primary, busy && styles.busy]}
          >
            <Text style={styles.primaryTxt}>{title}</Text>
          </Pressable>
        </View>
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  content: { padding: spacing.md, gap: spacing.sm },
  section: { color: colors.textMuted, fontFamily: fonts.uiSemiBold, marginBottom: spacing.sm },
  row: {
    minHeight: MIN_TOUCH,
    justifyContent: "center",
    paddingHorizontal: spacing.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  rowOn: { borderWidth: 2, borderColor: colors.accent },
  name: { color: colors.text, fontFamily: fonts.uiSemiBold },
  error: { color: colors.danger ?? colors.text, marginTop: spacing.sm },
  actions: { marginTop: spacing.lg },
  primary: {
    minHeight: MIN_TOUCH,
    borderRadius: radius.md,
    backgroundColor: colors.accent,
    alignItems: "center",
    justifyContent: "center",
  },
  busy: { opacity: 0.6 },
  primaryTxt: { color: colors.onHive, fontFamily: fonts.uiSemiBold },
});
