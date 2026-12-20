import { useLocalSearchParams, useRouter } from "expo-router";
import { Radio, Shuffle } from "lucide-react-native";
import React, { useState } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { fetchAutoPlaylistById, useArtist } from "@/api/queries";
import { groupDiscography } from "@/lib/discography";
import { usePlayer } from "@/player/PlayerProvider";
import { useApi } from "@/state/auth";
import { colors, fonts, spacing } from "@/state/theme";
import { TV_TYPE } from "@/tv/layout";
import { TV_POSTER } from "@/tv/tvTheme";
import { TVAction, TVDetail } from "@/tv/TVDetail";
import { QueryState } from "@/ui/QueryState";
import { Screen } from "@/ui/Screen";
import { Tile } from "@/ui/Tile.tv";

/** TV artist: Shuffle (focused first) and Artist radio, then each discography group (Albums, EPs,
 * Singles...) as a row of large covers. */
export default function TvArtistDetail(): React.ReactElement {
  const { id } = useLocalSearchParams<{ id: string }>();
  const artist = useArtist(id ?? "");
  const router = useRouter();
  const api = useApi();
  const { playSongs } = usePlayer();
  const [busy, setBusy] = useState<null | "shuffle" | "radio">(null);

  const start = async (kind: "shuffle" | "radio") => {
    setBusy(kind);
    try {
      const songs = await fetchAutoPlaylistById(api, kind === "shuffle" ? "by-artist" : "artist-radio", id ?? "");
      if (songs.length > 0) playSongs(songs, 0);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Screen padded={false}>
      <QueryState isLoading={artist.isLoading} isError={artist.isError} data={artist.data} onRetry={artist.refetch}>
        {(detail) => (
          <TVDetail
            posterPath={detail.image_path}
            square
            title={detail.name}
            overview={detail.bio_text}
            actions={
              <>
                <TVAction preferred primary icon={Shuffle} label={busy === "shuffle" ? "Loading..." : "Shuffle"} disabled={busy !== null} onPress={() => void start("shuffle")} />
                <TVAction icon={Radio} label={busy === "radio" ? "Loading..." : "Artist radio"} disabled={busy !== null} onPress={() => void start("radio")} />
              </>
            }
          >
            {groupDiscography(detail.albums).map((section) => (
              <View key={section.id} style={styles.section}>
                <Text accessibilityRole="header" style={styles.sectionTitle}>
                  {section.title}
                </Text>
                <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.row}>
                  {section.albums.map((al) => (
                    <Tile
                      key={al.id}
                      title={al.title}
                      subtitle={al.release_date ?? undefined}
                      artPath={al.cover_path}
                      size={TV_POSTER.tile}
                      onPress={() => router.push(`/music/album/${al.id}`)}
                    />
                  ))}
                </ScrollView>
              </View>
            ))}
          </TVDetail>
        )}
      </QueryState>
    </Screen>
  );
}

const styles = StyleSheet.create({
  section: { marginTop: spacing.lg },
  sectionTitle: { fontFamily: fonts.display, fontSize: TV_TYPE.heading, color: colors.text },
  row: { gap: spacing.lg, paddingVertical: spacing.md, paddingHorizontal: spacing.xs },
});
