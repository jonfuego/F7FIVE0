import { useLocalSearchParams, useRouter } from "expo-router";
import { Play } from "lucide-react-native";
import React from "react";
import { StyleSheet, View } from "react-native";

import { useMusicVideoRelease } from "@/api/queries";
import { spacing } from "@/state/theme";
import { playHref } from "@/tv/detailModel";
import { TVAction, TVDetail } from "@/tv/TVDetail";
import { QueryState } from "@/ui/QueryState";
import { Screen } from "@/ui/Screen";
import { TrackRow } from "@/ui/TrackRow.tv";

/** TV music video release: art and title, Play (the first video) with the remote on it, then every video
 * as a large row; Select plays it full screen. */
export default function TvMusicVideoRelease(): React.ReactElement {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const release = useMusicVideoRelease(id ?? "");

  return (
    <Screen padded={false}>
      <QueryState
        isLoading={release.isLoading}
        isError={release.isError}
        data={release.data}
        onRetry={release.refetch}
        isEmpty={(d) => d.videos.length === 0}
        emptyTitle="No videos"
        emptyMessage="This release has no videos yet."
      >
        {(r) => {
          const first = r.videos.find((v) => v.media_file_id);
          return (
            <TVDetail
              posterPath={r.cover_path}
              square
              title={r.title}
              facts={[r.artist_name, r.release_year].filter(Boolean).join(" · ")}
              actions={
                <TVAction
                  preferred
                  primary={!!first}
                  icon={Play}
                  label={first ? "Play" : "No videos available"}
                  disabled={!first}
                  onPress={() => first?.media_file_id && router.push(playHref(first.media_file_id))}
                />
              }
            >
              <View style={styles.list}>
                {r.videos.map((v) => (
                  <TrackRow
                    key={v.id}
                    title={v.title}
                    subtitle={v.media_file_id ? r.artist_name : "Not available"}
                    artPath={v.thumb_path ?? r.cover_path}
                    onPress={() => {
                      if (v.media_file_id) router.push(playHref(v.media_file_id));
                    }}
                  />
                ))}
              </View>
            </TVDetail>
          );
        }}
      </QueryState>
    </Screen>
  );
}

const styles = StyleSheet.create({
  list: { gap: spacing.xs, marginTop: spacing.md },
});
