import { useRouter } from "expo-router";
import React, { useEffect, useMemo, useState } from "react";
import { ActivityIndicator, FlatList, StyleSheet, Text, View } from "react-native";

import { useMovies } from "@/api/queries";
import { useApi } from "@/state/auth";
import { colors, fonts, spacing } from "@/state/theme";
import { TV_GRID_GAP } from "@/tv/layout";
import { useTVLayout } from "@/tv/useTVLayout";
import { TV_CONTROL, TV_RING_STYLE, TV_TYPE } from "@/tv/tvTheme";
import { TVFocusZone } from "@/tv/TVFocusZone";
import { TVPressable } from "@/tv/TVPressable";
import { useTVBack } from "@/tv/useTVBack";
import { PosterCard } from "@/ui/PosterCard.tv";

type CollectionSummary = {
  id: string;
  name: string;
  kind: string | null;
  item_count: number;
  tmdb_collection_id: number | null;
  is_auto: boolean;
  description: string | null;
};

type CollectionDetail = CollectionSummary & { items: { entity_kind: string; entity_id: string; sort_order: number }[] };

/** TV Collections: a grid of large, focusable collection cards. The phone opens a collection on a route
 * the app does not have (the tap lands on Not found); on the TV a collection opens in place as a grid of
 * its movie posters, and Back closes it to the list before it leaves the screen. */
export default function CollectionsScreen(): React.ReactElement {
  const api = useApi();
  const router = useRouter();
  const movies = useMovies();
  const { columns, itemWidth } = useTVLayout();
  const [collections, setCollections] = useState<CollectionSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<CollectionDetail | null>(null);
  const [opening, setOpening] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await api.json<CollectionSummary[]>("/api/library/collections");
        if (!cancelled) setCollections(data);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load collections");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [api]);

  useTVBack([{ name: "collection", active: open !== null, close: () => setOpen(null) }]);

  const openCollection = async (c: CollectionSummary) => {
    setOpening(c.id);
    try {
      setOpen(await api.json<CollectionDetail>(`/api/library/collections/${c.id}`));
    } catch {
      setError("Couldn't open that collection.");
    } finally {
      setOpening(null);
    }
  };

  const openMovies = useMemo(() => {
    if (!open) return [];
    const byId = new Map((movies.data ?? []).map((m) => [m.id, m]));
    return [...open.items]
      .sort((a, b) => a.sort_order - b.sort_order)
      .map((i) => (i.entity_kind === "movie" ? byId.get(i.entity_id) : undefined))
      .filter((m): m is NonNullable<typeof m> => !!m);
  }, [open, movies.data]);

  if (error) {
    return (
      <View style={styles.center}>
        <Text style={styles.error}>{error}</Text>
        <TVPressable
          hasTVPreferredFocus
          accessibilityRole="button"
          accessibilityLabel="Try again"
          onPress={() => {
            setError(null);
            setCollections(null);
            api.json<CollectionSummary[]>("/api/library/collections").then(setCollections, () => setError("Failed to load collections"));
          }}
          style={styles.button}
        >
          <Text style={styles.buttonText}>Try again</Text>
        </TVPressable>
      </View>
    );
  }

  if (collections === null) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={colors.hive} size="large" />
      </View>
    );
  }

  if (open) {
    return (
      <TVFocusZone>
        <Text style={styles.heading}>{open.name}</Text>
        <FlatList
          data={openMovies}
          keyExtractor={(m) => m.id}
          numColumns={columns}
          contentContainerStyle={styles.grid}
          columnWrapperStyle={styles.row}
          renderItem={({ item, index }) => (
            <PosterCard
              title={item.title}
              meta={item.year ? String(item.year) : undefined}
              artPath={item.poster_path}
              width={itemWidth}
              onPress={() => router.push(`/movies/movie/${item.id}`)}
              hasTVPreferredFocus={index === 0}
            />
          )}
        />
      </TVFocusZone>
    );
  }

  if (collections.length === 0) {
    return (
      <View style={styles.center}>
        <Text style={styles.heading}>No collections yet</Text>
      </View>
    );
  }

  return (
    <TVFocusZone>
      <FlatList
        data={collections}
        keyExtractor={(c) => c.id}
        numColumns={columns}
        contentContainerStyle={styles.grid}
        columnWrapperStyle={styles.row}
        renderItem={({ item, index }) => (
          <TVPressable
            hasTVPreferredFocus={index === 0}
            accessibilityRole="button"
            accessibilityLabel={`${item.name}, ${item.item_count} ${item.item_count === 1 ? "movie" : "movies"}`}
            onPress={() => void openCollection(item)}
            disabled={opening !== null}
            style={[styles.card, { width: itemWidth + TV_RING_STYLE.room }]}
            focusStyle={styles.cardFocused}
          >
            <View style={[styles.poster, { width: itemWidth, height: Math.round(itemWidth * 1.5) }]}>
              <Text style={styles.posterInitial}>{item.name.charAt(0).toUpperCase()}</Text>
            </View>
            <Text style={styles.name} numberOfLines={2}>
              {item.name}
            </Text>
            <Text style={styles.count}>
              {item.item_count} {item.item_count === 1 ? "movie" : "movies"}
            </Text>
          </TVPressable>
        )}
      />
    </TVFocusZone>
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: "center", justifyContent: "center", gap: spacing.lg, backgroundColor: colors.background },
  heading: { fontFamily: fonts.display, fontSize: TV_TYPE.title, color: colors.text, paddingVertical: spacing.md },
  error: { fontFamily: fonts.ui, fontSize: TV_TYPE.button, color: colors.hiveText },
  button: { minHeight: TV_CONTROL.button, paddingHorizontal: spacing.lg, borderRadius: 999, backgroundColor: colors.accent, alignItems: "center", justifyContent: "center" },
  buttonText: { fontFamily: fonts.uiBold, fontSize: TV_TYPE.button, color: colors.onHive },
  grid: { paddingBottom: spacing.xxl, paddingTop: spacing.sm },
  row: { gap: TV_GRID_GAP },
  card: { marginBottom: spacing.sm, borderRadius: 4 },
  cardFocused: { backgroundColor: colors.surfaceAlt },
  poster: { backgroundColor: colors.surfaceAlt, borderRadius: 4, alignItems: "center", justifyContent: "center" },
  posterInitial: { fontFamily: fonts.display, fontSize: TV_TYPE.display, color: colors.textMuted },
  name: { fontFamily: fonts.uiBold, fontSize: TV_TYPE.body, color: colors.text, marginTop: spacing.xs },
  count: { fontFamily: fonts.ui, fontSize: TV_TYPE.caption, color: colors.textMuted },
});
