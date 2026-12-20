import { useRouter } from "expo-router";
import React, { useEffect, useState } from "react";
import { ScrollView, StyleSheet, TextInput, View } from "react-native";

import { useSearch } from "@/api/queries";
import { colors, fonts, radius, spacing } from "@/state/theme";
import { tvFieldRing } from "@/tv/ring";
import { TV_CONTROL, TV_POSTER, TV_TYPE } from "@/tv/tvTheme";
import { TVFocusZone } from "@/tv/TVFocusZone";
import { QueryState } from "@/ui/QueryState";
import { Screen } from "@/ui/Screen";
import { Tile } from "@/ui/Tile.tv";

/** TV search: the field takes the remote's focus when the tab opens (a ring shows it; Select brings up
 * the on-screen keyboard or the remote's voice key fills it), and Down moves from the field into the
 * result grid. Result tiles are the shared TV tiles, so each one is a visible, 24 sp remote stop. */
export default function TvSearch(): React.ReactElement {
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [fieldFocused, setFieldFocused] = useState(false);
  const router = useRouter();

  useEffect(() => {
    const t = setTimeout(() => setQ(text), 300);
    return () => clearTimeout(t);
  }, [text]);

  const results = useSearch(q);

  return (
    <Screen title="Search">
      <TVFocusZone>
        <View style={styles.box}>
          <TextInput
            style={[styles.input, tvFieldRing(fieldFocused)]}
            placeholder="Search"
            placeholderTextColor={colors.textFaint}
            value={text}
            onChangeText={setText}
            onFocus={() => setFieldFocused(true)}
            onBlur={() => setFieldFocused(false)}
            hasTVPreferredFocus
            returnKeyType="search"
            accessibilityLabel="Search query"
          />
        </View>
        {q.trim().length === 0 ? (
          <View style={styles.flex} />
        ) : (
          <QueryState
            isLoading={results.isLoading}
            isError={results.isError}
            data={results.data}
            onRetry={results.refetch}
            isEmpty={(d) => d.length === 0}
            emptyTitle="No results"
            emptyMessage="Nothing in your library matches that."
          >
            {(rows) => (
              <ScrollView contentContainerStyle={styles.grid}>
                {rows.map((r) => (
                  <Tile
                    key={`${r.kind}-${r.id}`}
                    title={r.title}
                    subtitle={r.subtitle ?? r.kind}
                    artPath={r.poster_path}
                    size={TV_POSTER.tile}
                    onPress={() => {
                      if (r.kind === "album") router.push(`/music/album/${r.id}`);
                      else if (r.kind === "movie") router.push(`/movies/movie/${r.id}`);
                      else if (r.kind === "series") router.push(`/movies/show/${r.id}`);
                      else router.push(`/watch/${r.id}`);
                    }}
                  />
                ))}
              </ScrollView>
            )}
          </QueryState>
        )}
      </TVFocusZone>
    </Screen>
  );
}

const styles = StyleSheet.create({
  box: { paddingVertical: spacing.md },
  input: {
    minHeight: TV_CONTROL.field,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    paddingHorizontal: spacing.lg,
    color: colors.text,
    fontFamily: fonts.ui,
    fontSize: TV_TYPE.button,
  },
  flex: { flex: 1 },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.lg, paddingBottom: spacing.xxl },
});
