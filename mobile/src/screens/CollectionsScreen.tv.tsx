import { useRouter } from "expo-router";
import React, { useEffect, useMemo, useState } from "react";
import { ActivityIndicator, FlatList, StyleSheet, Text, View } from "react-native";

import { useMovies } from "@/api/queries";
import { useApi } from "@/state/auth";
import { colors, fonts, spacing } from "@/state/theme";
import { TV_MIN } from "@/tv/sizes";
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

const COLUMNS = 5;

/** TV Collections: a grid of large, focusable collection cards. The phone opens a collection on a route
 * the app does not have (the tap lands on Not found); on the TV a collection opens in place as a grid of
 * its movie posters, and Back closes it to the list before it leaves the screen. */
export default function CollectionsScreen(): React.ReactElement {
  const api = useApi();
  const router = useRouter();
  const movies = useMovies();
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
          numColumns={COLUMNS}
          contentContainerStyle={styles.grid}
          columnWrapperStyle={styles.row}
          renderItem={({ item, index }) => (
            <PosterCard
              title={item.title}
              meta={item.year ? String(item.year) : undefined}
              artPath={item.poster_path}
              width={TV_MIN.poster}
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
        numColumns={COLUMNS}
        contentContainerStyle={styles.grid}
        columnWrapperStyle={styles.row}
        renderItem={({ item, index }) => (
          <TVPressable
            hasTVPreferredFocus={index === 0}
            accessibilityRole="button"
            accessibilityLabel={`${item.name}, ${item.item_count} ${item.item_count === 1 ? "movie" : "movies"}`}
            onPress={() => void openCollection(item)}
            disabled={opening !== null}
            style={styles.card}
            focusStyle={styles.cardFocused}
          >
            <View style={styles.poster}>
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
  heading: { fontFamily: fonts.display, fontSize: 40, color: colors.text, paddingVertical: spacing.md },
  error: { fontFamily: fonts.ui, fontSize: 26, color: colors.hiveText },
  button: { minHeight: 64, paddingHorizontal: spacing.xl, borderRadius: 999, backgroundColor: colors.accent, alignItems: "center", justifyContent: "center" },
  buttonText: { fontFamily: fonts.uiBold, fontSize: 26, color: colors.onHive },
  grid: { paddingBottom: spacing.xxl, paddingTop: spacing.sm },
  row: { gap: spacing.lg },
  card: { width: TV_MIN.poster + 8, marginBottom: spacing.lg, borderRadius: 4 },
  cardFocused: { backgroundColor: colors.surfaceAlt },
  poster: { width: TV_MIN.poster, height: Math.round(TV_MIN.poster * 1.5), backgroundColor: colors.surfaceAlt, borderRadius: 4, alignItems: "center", justifyContent: "center" },
  posterInitial: { fontFamily: fonts.display, fontSize: 72, color: colors.textMuted },
  name: { fontFamily: fonts.uiBold, fontSize: 24, color: colors.text, marginTop: spacing.xs },
  count: { fontFamily: fonts.ui, fontSize: 22, color: colors.textMuted },
});
