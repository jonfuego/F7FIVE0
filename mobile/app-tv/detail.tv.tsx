import { useLocalSearchParams } from "expo-router";
import React from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useAlbum } from "@/api/queries";
import type { SongRow } from "@/api/types";
import { usePlayer } from "@/player/PlayerProvider";
import { colors, fonts, spacing } from "@/state/theme";
import { TVFocusZone } from "@/tv/TVFocusZone";
import { TVPressable } from "@/tv/TVPressable";
import { TV_CONTROL, TV_TYPE, TV_WIDTH } from "@/tv/tvTheme";
import { Artwork } from "@/ui/Artwork";
import { QueryState } from "@/ui/QueryState";
import { Screen } from "@/ui/Screen";
import { TrackRow } from "@/ui/TrackRow.tv";

/** TV album detail: large art, a "Play album" button that takes initial D-pad focus (Select plays),
 * and a focusable track list under it. The screen is one focus zone, so coming back to it (Back from
 * the player) returns to the track you were on. */
export default function TvDetail(): React.ReactElement {
  const { id } = useLocalSearchParams<{ id: string }>();
  const album = useAlbum(id ?? "");
  const { playSongs } = usePlayer();

  return (
    <Screen title="Details">
      <QueryState isLoading={album.isLoading} isError={album.isError} data={album.data} onRetry={album.refetch}>
        {(detail) => {
          const songs: SongRow[] = detail.tracks.map((t) => ({
            id: t.id,
            title: t.title,
            track_number: t.track_number,
            disc_number: t.disc_number,
            duration_sec: t.duration_sec,
            album_id: detail.id,
            album_title: detail.title,
            cover_path: detail.cover_path,
            artist_id: detail.artist_id,
            artist_name: detail.artist_name ?? "",
            media_files: t.media_files,
          }));
          return (
            <TVFocusZone>
              <ScrollView contentContainerStyle={styles.scroll}>
                <View style={styles.header}>
                  <Artwork path={detail.cover_path} size={TV_WIDTH.albumArt} rounded />
                  <View style={styles.meta}>
                    <Text style={styles.title}>{detail.title}</Text>
                    <Text style={styles.sub}>{detail.artist_name}</Text>
                    <TVPressable
                      hasTVPreferredFocus
                      onPress={() => playSongs(songs, 0)}
                      accessibilityRole="button"
                      accessibilityLabel="Play album"
                      style={styles.play}
                      focusStyle={styles.playFocused}
                    >
                      <Text style={styles.playTxt}>Play album</Text>
                    </TVPressable>
                  </View>
                </View>
                {songs.map((s, i) => (
                  <TrackRow key={s.id} title={s.title} subtitle={s.artist_name} artPath={s.cover_path} onPress={() => playSongs(songs, i)} />
                ))}
              </ScrollView>
            </TVFocusZone>
          );
        }}
      </QueryState>
    </Screen>
  );
}

const styles = StyleSheet.create({
  scroll: { paddingBottom: spacing.xxl },
  play: {
    alignSelf: "flex-start",
    marginTop: spacing.md,
    minHeight: TV_CONTROL.button,
    paddingHorizontal: spacing.lg,
    justifyContent: "center",
    borderRadius: 999,
    backgroundColor: colors.accent,
  },
  playFocused: { backgroundColor: colors.hiveHover },
  playTxt: { fontFamily: fonts.uiBold, fontSize: TV_TYPE.button, color: colors.onHive },
  header: { flexDirection: "row", gap: spacing.xl, paddingVertical: spacing.xl, alignItems: "center" },
  meta: { flex: 1, gap: spacing.sm },
  title: { fontFamily: fonts.display, fontSize: TV_TYPE.display, color: colors.text },
  sub: { fontFamily: fonts.ui, fontSize: TV_TYPE.heading, color: colors.textMuted },
});
