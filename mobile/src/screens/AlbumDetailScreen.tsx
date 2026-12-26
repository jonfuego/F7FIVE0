import { useLocalSearchParams } from "expo-router";
import { Ellipsis, Play, Shuffle } from "lucide-react-native";
import React, { useEffect, useRef, useState } from "react";
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View, RefreshControl } from "react-native";

import { fetchAutoPlaylistById, useAlbum } from "@/api/queries";
import type { SongRow } from "@/api/types";
import { albumDownloadSummary, downloadConfirmation, trackDownloadStatus } from "@/download/albumStatus";
import { useDownloads } from "@/download/DownloadProvider";
import { songEntries } from "@/download/entries";
import { artistRadioId, artistRadioNotice, startArtistRadio } from "@/player/artistRadio";
import { usePlayer } from "@/player/PlayerProvider";
import { WatchTogetherButton } from "@/room/WatchTogetherButton";
import { useApi } from "@/state/auth";
import { colors, fonts, MIN_TOUCH, spacing, typography } from "@/state/theme";
import { AlbumTileMenu } from "@/ui/AlbumTileMenu";
import { Artwork } from "@/ui/Artwork";
import { BackButton } from "@/ui/BackButton";
import { Icon } from "@/ui/Icon";
import { QueryState } from "@/ui/QueryState";
import { Screen } from "@/ui/Screen";
import { TrackRow } from "@/ui/TrackRow";

function shuffled<T>(arr: T[]): T[] {
  const a = [...arr];
  for (let i = a.length - 1; i > 0; i -= 1) {
    const j = Math.floor((i * 2654435761) % (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

export default function AlbumDetailScreen(): React.ReactElement {
  const { id } = useLocalSearchParams<{ id: string }>();
  const album = useAlbum(id ?? "");
  const api = useApi();
  const { playSongs, playNext, addToQueue, nowPlaying, starting } = usePlayer();
  const { state: downloads, enqueueMany } = useDownloads();
  const [menuOpen, setMenuOpen] = useState(false);
  // Confirmation after Download is tapped; clears itself after a few seconds.
  const [notice, setNotice] = useState<string | null>(null);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (noticeTimer.current) clearTimeout(noticeTimer.current);
    },
    [],
  );
  const showNotice = (msg: string) => {
    setNotice(msg);
    if (noticeTimer.current) clearTimeout(noticeTimer.current);
    noticeTimer.current = setTimeout(() => setNotice(null), 5000);
  };

  return (
    <Screen
      title="Album"
      right={<BackButton fallback="/music" />}
    >
      <QueryState
        isLoading={album.isLoading}
        isError={album.isError}
        data={album.data}
        onRetry={album.refetch}
      >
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
          const entries = songEntries(songs, detail.title);
          const fileIds = entries.map((e) => e.mediaFileId);
          const summary = albumDownloadSummary(downloads, fileIds);
          const download = () => {
            const accepted = enqueueMany(entries);
            showNotice(downloadConfirmation(downloads, fileIds, accepted));
          };
          const radioArtistId = artistRadioId(detail);
          const artistRadio = async () => {
            if (!radioArtistId) return;
            const outcome = await startArtistRadio(
              () => fetchAutoPlaylistById(api, "artist-radio", radioArtistId),
              (radio) => playSongs(radio, 0),
            );
            const msg = artistRadioNotice(outcome);
            if (msg) showNotice(msg);
          };
          return (
            <ScrollView
              refreshControl={
                <RefreshControl refreshing={album.isFetching} onRefresh={album.refetch} tintColor={colors.accent} />
              }
            >
              <View style={styles.header}>
                <Artwork path={detail.cover_path} size={140} rounded />
                <Text style={styles.title}>{detail.title}</Text>
                <Text style={styles.sub}>{detail.artist_name}</Text>
                <View style={styles.actions}>
                  <Pressable
                    accessibilityRole="button"
                    accessibilityLabel="Play album"
                    accessibilityState={{ disabled: starting, busy: starting }}
                    disabled={starting}
                    onPress={() => playSongs(songs, 0)}
                    style={({ pressed }) => [styles.shuffleBtn, (pressed || starting) && styles.pressed]}
                  >
                    {starting ? (
                      <ActivityIndicator size="small" color={colors.background} />
                    ) : (
                      <Icon icon={Play} size={18} color={colors.background} fill />
                    )}
                    <Text style={styles.shuffleText}>Play</Text>
                  </Pressable>
                  <Pressable
                    accessibilityRole="button"
                    accessibilityLabel="Shuffle album"
                    accessibilityState={{ disabled: starting, busy: starting }}
                    disabled={starting}
                    onPress={() => playSongs(shuffled(songs), 0)}
                    style={({ pressed }) => [styles.shuffleBtn, (pressed || starting) && styles.pressed]}
                  >
                    {starting ? (
                      <ActivityIndicator size="small" color={colors.background} />
                    ) : (
                      <Icon icon={Shuffle} size={18} color={colors.background} />
                    )}
                    <Text style={styles.shuffleText}>Shuffle</Text>
                  </Pressable>
                  <WatchTogetherButton
                    mediaFileId={songs[0]?.media_files[0]?.id ?? ""}
                    mediaFileIds={songs.map((s) => s.media_files[0]?.id).filter((id): id is string => !!id)}
                    compact
                  />
                  <Pressable
                    accessibilityRole="button"
                    accessibilityLabel="Album options"
                    onPress={() => setMenuOpen(true)}
                    style={styles.kebab}
                  >
                    <Icon icon={Ellipsis} size={22} color={colors.text} />
                  </Pressable>
                </View>
                {summary.label ? (
                  <Text
                    style={[styles.status, summary.state === "failed" && styles.statusFailed]}
                    accessibilityLabel={`Album download: ${summary.label}`}
                  >
                    {summary.label}
                  </Text>
                ) : null}
                {notice ? (
                  <Text style={styles.notice} accessibilityLiveRegion="polite" accessibilityRole="alert">
                    {notice}
                  </Text>
                ) : null}
              </View>
              {songs.map((s, i) => (
                <TrackRow
                  key={s.id}
                  title={s.title}
                  subtitle={s.artist_name}
                  artPath={s.cover_path}
                  active={nowPlaying?.mediaFileId === s.media_files[0]?.id}
                  downloadStatus={trackDownloadStatus(downloads, s.media_files[0]?.id)}
                  downloadProgress={downloads.items.find((it) => it.id === s.media_files[0]?.id)?.progress}
                  onPress={() => playSongs(songs, i)}
                  menu={{ song: s, playSongs, playNext, addToQueue }}
                />
              ))}
              <AlbumTileMenu
                visible={menuOpen}
                title={detail.title}
                onPlayNow={() => playSongs(songs, 0)}
                onPlayNext={() => void playNext(songs)}
                onAddToQueue={() => void addToQueue(songs)}
                onShuffle={() => playSongs(shuffled(songs), 0)}
                onArtistRadio={radioArtistId ? () => void artistRadio() : undefined}
                onDownload={download}
                onClose={() => setMenuOpen(false)}
              />
            </ScrollView>
          );
        }}
      </QueryState>
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: { alignItems: "center", gap: spacing.xs, paddingVertical: spacing.lg },
  title: { ...typography.heading, textAlign: "center" },
  sub: { ...typography.body, color: colors.textMuted },
  actions: { flexDirection: "row", alignItems: "center", gap: spacing.md, marginTop: spacing.md },
  shuffleBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    minHeight: MIN_TOUCH,
    paddingHorizontal: spacing.lg,
    borderRadius: 999,
    backgroundColor: colors.accent,
  },
  shuffleText: { fontFamily: fonts.uiSemiBold, color: colors.background, fontSize: 15 },
  status: { ...typography.caption, marginTop: spacing.sm, color: colors.accent },
  statusFailed: { color: colors.danger },
  notice: { ...typography.caption, marginTop: spacing.xs, color: colors.text },
  pressed: { opacity: 0.8 },
  kebab: { minWidth: MIN_TOUCH, minHeight: MIN_TOUCH, alignItems: "center", justifyContent: "center" },
});
