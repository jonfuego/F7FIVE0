import TvArtistDetail from "@/screens/tv/ArtistDetail";
import { tvOr } from "@/screens/tv/tvOr";
import { useLocalSearchParams, useRouter } from "expo-router";
import { Radio, Shuffle } from "lucide-react-native";
import React, { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View, RefreshControl } from "react-native";

import { fetchAutoPlaylistById, useArtist } from "@/api/queries";
import { groupDiscography } from "@/lib/discography";
import { usePlayer } from "@/player/PlayerProvider";
import { useApi } from "@/state/auth";
import { colors, fonts, MIN_TOUCH, radius, spacing, typography } from "@/state/theme";
import { Artwork } from "@/ui/Artwork";
import { BackButton } from "@/ui/BackButton";
import { Icon } from "@/ui/Icon";
import { QueryState } from "@/ui/QueryState";
import { Screen } from "@/ui/Screen";
import { Tile } from "@/ui/Tile";

function ArtistDetailScreen(): React.ReactElement {
  const { id } = useLocalSearchParams<{ id: string }>();
  const artist = useArtist(id ?? "");
  const router = useRouter();
  const api = useApi();
  const { playSongs } = usePlayer();
  const [busy, setBusy] = useState<null | "shuffle" | "radio">(null);

  // by-artist = shuffle the artist's own tracks; artist-radio = similar-artist
  // radio. Both are auto-playlist kinds reached via fetchMixSongs' composite id.
  const start = async (kind: "shuffle" | "radio") => {
    setBusy(kind);
    try {
      const apKind = kind === "shuffle" ? "by-artist" : "artist-radio";
      const songs = await fetchAutoPlaylistById(api, apKind, id ?? "");
      if (songs.length > 0) playSongs(songs, 0);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Screen title="Artist" right={<BackButton fallback="/music" />}>
      <QueryState
        isLoading={artist.isLoading}
        isError={artist.isError}
        data={artist.data}
        onRetry={artist.refetch}
      >
        {(detail) => (
          <ScrollView
            refreshControl={
              <RefreshControl refreshing={artist.isFetching} onRefresh={artist.refetch} tintColor={colors.accent} />
            }
          >
            <View style={styles.header}>
              <Artwork path={detail.image_path} size={140} rounded />
              <Text style={styles.title}>{detail.name}</Text>
              {detail.bio_text ? (
                <Text style={styles.bio} numberOfLines={4}>
                  {detail.bio_text}
                </Text>
              ) : null}
              <View style={styles.actions}>
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel="Shuffle artist"
                  disabled={busy !== null}
                  onPress={() => void start("shuffle")}
                  style={({ pressed }) => [styles.primary, pressed && styles.pressed]}
                >
                  <Icon icon={Shuffle} size={18} color={colors.background} />
                  <Text style={styles.primaryText}>{busy === "shuffle" ? "Loading..." : "Shuffle"}</Text>
                </Pressable>
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel="Artist radio"
                  disabled={busy !== null}
                  onPress={() => void start("radio")}
                  style={({ pressed }) => [styles.ghost, pressed && styles.pressed]}
                >
                  <Icon icon={Radio} size={18} color={colors.text} />
                  <Text style={styles.ghostText}>{busy === "radio" ? "Loading..." : "Artist radio"}</Text>
                </Pressable>
              </View>
            </View>
            {/* Albums, EPs, Singles, Other; empty sections are left out. */}
            {groupDiscography(detail.albums).map((section) => (
              <View key={section.id}>
                <Text accessibilityRole="header" style={styles.section}>
                  {section.title}
                </Text>
                <View style={styles.grid}>
                  {section.albums.map((al) => (
                    <Tile
                      key={al.id}
                      title={al.title}
                      subtitle={al.release_date ?? undefined}
                      artPath={al.cover_path}
                      size={108}
                      onPress={() => router.push(`/music/album/${al.id}`)}
                    />
                  ))}
                </View>
              </View>
            ))}
          </ScrollView>
        )}
      </QueryState>
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: { alignItems: "center", gap: spacing.xs, paddingVertical: spacing.lg },
  title: { ...typography.heading, fontFamily: fonts.display, fontSize: 28, textAlign: "center" },
  bio: { ...typography.caption, textAlign: "center", paddingHorizontal: spacing.lg },
  actions: { flexDirection: "row", gap: spacing.md, marginTop: spacing.md },
  primary: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    minHeight: MIN_TOUCH,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.pill,
    backgroundColor: colors.accent,
  },
  primaryText: { fontFamily: fonts.uiSemiBold, color: colors.background, fontSize: 15 },
  ghost: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    minHeight: MIN_TOUCH,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.line,
  },
  ghostText: { fontFamily: fonts.uiMedium, color: colors.text, fontSize: 15 },
  pressed: { opacity: 0.8 },
  section: { ...typography.label, marginTop: spacing.lg, marginBottom: spacing.sm },
  grid: { flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between", gap: spacing.md },
});

/** The phone keeps the screen above; the TV build swaps in its own (src/screens/tv/ArtistDetail.tv.tsx). */
export default tvOr(ArtistDetailScreen, TvArtistDetail);
