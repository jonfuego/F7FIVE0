import { useRouter } from "expo-router";
import React, { memo, useMemo, useRef } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useAlbums, useContinueWatching, useMovies, useOnDeck, useRecent, useShows } from "@/api/queries";
import { colors, fonts, spacing } from "@/state/theme";
import { buildRails, createInfoStore, initialFocus, itemInfo, type FocusSpot, type InfoStore, type Rail, type RailItem } from "@/tv/homeRows";
import { TV_GRID_GAP, TV_TYPE } from "@/tv/layout";
import { TV_POSTER } from "@/tv/tvTheme";
import { TVFocusZone } from "@/tv/TVFocusZone";
import { TVInfoPanel } from "@/tv/TVInfoPanel";
import { ContinueWatchingCard } from "@/ui/ContinueWatchingCard.tv";
import { PosterCard } from "@/ui/PosterCard.tv";
import { useRoom } from "@/room/RoomContext";
import { TVInviteBanner } from "@/room/TVInviteBanner";
import { QueryState } from "@/ui/QueryState";
import { Tile } from "@/ui/Tile.tv";

/** 10-foot Home: a details panel pinned on top (the title, year, runtime and overview of the card the
 * remote is on) over rows of large posters: Continue Watching, Recently Added, then a row per library.
 * The remote starts on the first card; Select opens that title's TV detail screen, whose first button
 * is Play (or Resume). Rows with nothing in them are left out, and an empty library says so with a
 * Refresh button that takes the focus. */
export default function TvBrowse(): React.ReactElement {
  const deck = useOnDeck();
  const cont = useContinueWatching();
  const recent = useRecent();
  const movies = useMovies();
  const shows = useShows();
  const albums = useAlbums();
  const storeRef = useRef<InfoStore | null>(null);
  if (storeRef.current === null) storeRef.current = createInfoStore();
  const store = storeRef.current;

  const rails = useMemo(
    () => buildRails({ deck: deck.data, continuing: cont.data, recent: recent.data, movies: movies.data, shows: shows.data, albums: albums.data }),
    [deck.data, cont.data, recent.data, movies.data, shows.data, albums.data],
  );
  const queries = [deck, cont, recent, movies, shows, albums];
  const settled = queries.some((q) => q.data !== undefined);
  const refetchAll = () => queries.forEach((q) => void q.refetch());
  const focus = initialFocus(rails);
  const router = useRouter();
  const room = useRoom();
  // Watch Together: the newest invite (or the first still open) as a banner over the rows.
  const invite = room.enabled ? room.view.toast ?? room.view.invites[0] ?? null : null;

  return (
    <TVFocusZone>
      {invite && room.actions ? (
        <TVInviteBanner
          invite={invite}
          onJoin={() => {
            void room.actions
              ?.join(invite.room_id)
              .then((snap) => {
                if (snap.state.media_file_id) router.push(`/watch/${snap.state.media_file_id}`);
              })
              .catch(() => undefined);
          }}
          onDecline={() => void room.actions?.decline(invite.room_id).catch(() => undefined)}
        />
      ) : null}
      <TVInfoPanel store={store} fallbackTitle="Home" />
      <QueryState
        isLoading={!settled && queries.some((q) => q.isLoading)}
        isError={!settled && queries.every((q) => q.isError)}
        data={settled ? rails : undefined}
        onRetry={refetchAll}
        isEmpty={(r) => r.length === 0}
        emptyTitle="Your library is empty"
        emptyMessage="Add movies, shows or music on your server and they will show up here."
      >
        {(rs) => (
          <ScrollView contentContainerStyle={styles.content} showsVerticalScrollIndicator={false}>
            {rs.map((rail) => (
              <HomeRail key={rail.key} rail={rail} focus={focus} store={store} />
            ))}
          </ScrollView>
        )}
      </QueryState>
    </TVFocusZone>
  );
}

const HomeRail = memo(function HomeRail({ rail, focus, store }: { rail: Rail; focus: FocusSpot | null; store: InfoStore }): React.ReactElement {
  const router = useRouter();
  return (
    <View style={styles.rail}>
      <Text style={styles.railTitle} accessibilityRole="header">
        {rail.title}
      </Text>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.row}>
        {rail.items.map((item, index) => (
          <HomeCard
            key={item.key}
            item={item}
            wide={rail.wide}
            preferred={focus?.rail === rail.key && focus.index === index}
            onFocused={() => store.set(itemInfo(item))}
            onOpen={() => router.push(item.href)}
          />
        ))}
      </ScrollView>
    </View>
  );
});

function HomeCard({
  item,
  wide,
  preferred,
  onFocused,
  onOpen,
}: {
  item: RailItem;
  wide: boolean;
  preferred: boolean;
  onFocused: () => void;
  onOpen: () => void;
}): React.ReactElement {
  if (wide) {
    return (
      <ContinueWatchingCard
        title={item.title}
        subtitle={item.subtitle}
        artPath={item.artPath}
        positionSec={item.positionSec}
        durationSec={item.durationSec}
        width={TV_POSTER.wide}
        hasTVPreferredFocus={preferred}
        onFocusGain={onFocused}
        onPress={onOpen}
      />
    );
  }
  if (item.square) {
    return (
      <Tile
        title={item.title}
        subtitle={item.subtitle}
        artPath={item.artPath}
        size={TV_POSTER.tile}
        hasTVPreferredFocus={preferred}
        onFocusGain={onFocused}
        onPress={onOpen}
      />
    );
  }
  return (
    <PosterCard
      title={item.title}
      meta={item.subtitle}
      artPath={item.artPath}
      width={TV_POSTER.row}
      hasTVPreferredFocus={preferred}
      onFocusGain={onFocused}
      onPress={onOpen}
    />
  );
}

const styles = StyleSheet.create({
  content: { paddingBottom: spacing.xl },
  rail: { marginBottom: spacing.md },
  railTitle: { fontFamily: fonts.display, fontSize: TV_TYPE.heading, letterSpacing: 1, color: colors.text, marginBottom: spacing.xs },
  row: { gap: TV_GRID_GAP, paddingVertical: spacing.sm, paddingHorizontal: spacing.sm },
});
