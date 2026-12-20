import { useLocalSearchParams, useRouter } from "expo-router";
import React from "react";

import { useMusicVideoArtist } from "@/api/queries";
import { QueryState } from "@/ui/QueryState";
import { RefreshableGrid } from "@/ui/RefreshableGrid";
import { Screen } from "@/ui/Screen";
import { Tile } from "@/ui/Tile.tv";
import { useGrid } from "@/ui/useGrid";
import { TVFocusZone } from "@/tv/TVFocusZone";
import { TV_POSTER } from "@/tv/tvTheme";

/** TV music video artist: their releases as a grid of large covers; the remote starts on the first. */
export default function TvMusicVideoArtist(): React.ReactElement {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const artist = useMusicVideoArtist(id ?? "");
  const { columns } = useGrid(false);

  return (
    <Screen title={artist.data?.name ?? "Music Videos"}>
      <QueryState
        isLoading={artist.isLoading}
        isError={artist.isError}
        data={artist.data}
        onRetry={artist.refetch}
        isEmpty={(d) => d.releases.length === 0}
        emptyTitle="No releases"
        emptyMessage="This artist has no music video releases yet."
      >
        {(a) => (
          <TVFocusZone>
            <RefreshableGrid
              data={a.releases}
              numColumns={columns}
              keyExtractor={(r) => r.id}
              refreshing={artist.isFetching}
              onRefresh={artist.refetch}
              renderItem={({ item, index }) => (
                <Tile
                  title={item.title}
                  subtitle={[item.release_year, `${item.video_count} videos`].filter(Boolean).join(" · ")}
                  artPath={item.cover_path}
                  size={TV_POSTER.tile}
                  hasTVPreferredFocus={index === 0}
                  onPress={() => router.push(`/movies/mv-release/${item.id}`)}
                />
              )}
            />
          </TVFocusZone>
        )}
      </QueryState>
    </Screen>
  );
}
