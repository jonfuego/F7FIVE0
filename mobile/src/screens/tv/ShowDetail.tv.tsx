import { useLocalSearchParams, useRouter } from "expo-router";
import { CircleCheck, Play } from "lucide-react-native";
import React, { useEffect, useMemo, useState } from "react";
import { StyleSheet, Text, View } from "react-native";

import { markUnwatched, markWatched } from "@/api/media";
import { useAllProgress, useSeries } from "@/api/queries";
import type { Episode } from "@/api/types";
import { nextUnwatchedEpisode, type ProgressMap } from "@/player/onDeck";
import { useApi } from "@/state/auth";
import { invalidateWatchState } from "@/state/query";
import { colors, fonts, radius, spacing } from "@/state/theme";
import { playHref, showPrimary } from "@/tv/detailModel";
import { TV_TYPE } from "@/tv/layout";
import { TV_CONTROL } from "@/tv/tvTheme";
import { TVAction, TVDetail } from "@/tv/TVDetail";
import { TVPressable } from "@/tv/TVPressable";
import { ChipBar } from "@/ui/ChipBar.tv";
import { Icon } from "@/ui/Icon";
import { QueryState } from "@/ui/QueryState";
import { Screen } from "@/ui/Screen";
import { groupSeasons, seasonTitle } from "@/ui/seasons";

/** TV show detail: key art and synopsis, then the first button (Resume the episode in progress, or Play
 * the next unwatched one) with the remote on it, a season row when there is more than one season, and
 * the season's episodes as large rows. Select plays an episode (it resumes by itself); holding Select
 * toggles watched. */
export default function TvShowDetail(): React.ReactElement {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const api = useApi();
  const series = useSeries(id ?? "");
  const progress = useAllProgress();
  const [season, setSeason] = useState<number | null>(null);
  const [watched, setWatched] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (!progress.data) return;
    setWatched(new Set(progress.data.filter((p) => !!p.completed_at).map((p) => p.media_file_id)));
  }, [progress.data]);

  const progressMap = useMemo<ProgressMap>(() => {
    const m: ProgressMap = {};
    for (const p of progress.data ?? []) {
      m[p.media_file_id] = { position_sec: p.position_sec, completed_at: watched.has(p.media_file_id) ? p.completed_at ?? "local" : null };
    }
    for (const fid of watched) if (!m[fid]) m[fid] = { position_sec: 0, completed_at: "local" };
    return m;
  }, [progress.data, watched]);
  const onDeckEp = useMemo(() => (series.data ? nextUnwatchedEpisode(series.data.episodes, progressMap) : null), [series.data, progressMap]);
  const seasons = useMemo<[number, Episode[]][]>(() => groupSeasons(series.data?.episodes ?? []), [series.data]);
  const current = season ?? onDeckEp?.season_number ?? seasons[0]?.[0] ?? null;
  const episodes = seasons.find(([n]) => n === current)?.[1] ?? [];

  const toggleWatched = async (fileId: string) => {
    const isOn = watched.has(fileId);
    setWatched((prev) => {
      const next = new Set(prev);
      if (isOn) next.delete(fileId);
      else next.add(fileId);
      return next;
    });
    if (isOn) await markUnwatched(api, fileId).catch(() => {});
    else await markWatched(api, fileId).catch(() => {});
    invalidateWatchState();
  };

  return (
    <Screen padded={false}>
      <QueryState
        isLoading={series.isLoading}
        isError={series.isError}
        data={series.data}
        onRetry={series.refetch}
        isEmpty={(d) => d.episodes.length === 0}
        emptyTitle="No episodes yet"
        emptyMessage="Episodes will appear here once they're in your library."
      >
        {(s) => {
          const primary = showPrimary(onDeckEp, progressMap);
          return (
            <TVDetail
              backdropPath={s.poster_path}
              posterPath={s.poster_path}
              title={s.title}
              facts={s.year ? String(s.year) : null}
              overview={s.overview?.trim() ? s.overview : null}
              actions={
                <TVAction
                  preferred
                  primary={!!primary.href}
                  icon={Play}
                  label={primary.label}
                  disabled={!primary.href}
                  onPress={() => primary.href && router.push(primary.href)}
                />
              }
            >
              {seasons.length > 1 && current !== null ? (
                <ChipBar
                  options={seasons.map(([n]) => ({ key: String(n), label: seasonTitle(n) }))}
                  value={String(current)}
                  onChange={(k) => setSeason(Number(k))}
                  divider={false}
                />
              ) : null}
              <View style={styles.list}>
                {episodes.map((ep) => {
                  const fileId = ep.media_files[0]?.id;
                  const isWatched = !!fileId && watched.has(fileId);
                  const label = `${ep.episode_number}. ${ep.title ?? `Episode ${ep.episode_number}`}`;
                  return (
                    <TVPressable
                      key={ep.id}
                      disabled={!fileId}
                      accessibilityRole="button"
                      accessibilityLabel={fileId ? `Play ${label}` : `${label}, not available`}
                      onPress={() => fileId && router.push(playHref(fileId))}
                      onLongPress={() => fileId && void toggleWatched(fileId)}
                      style={[styles.row, !fileId && { opacity: 0.4 }]}
                      focusStyle={styles.rowFocused}
                    >
                      <View style={styles.rowText}>
                        <Text style={styles.epTitle} numberOfLines={1}>
                          {label}
                        </Text>
                        {ep.overview ? (
                          <Text style={styles.epOverview} numberOfLines={2}>
                            {ep.overview}
                          </Text>
                        ) : null}
                      </View>
                      {isWatched ? <Icon icon={CircleCheck} size={TV_CONTROL.iconGlyph + 4} color={colors.accent} /> : null}
                    </TVPressable>
                  );
                })}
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
  row: { flexDirection: "row", alignItems: "center", gap: spacing.lg, minHeight: TV_CONTROL.row + 20, paddingHorizontal: spacing.lg, paddingVertical: spacing.sm, borderRadius: radius.md },
  rowFocused: { backgroundColor: colors.surfaceAlt },
  rowText: { flex: 1, gap: spacing.xs },
  epTitle: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.button, color: colors.text },
  epOverview: { fontFamily: fonts.ui, fontSize: TV_TYPE.caption, color: colors.textMuted },
});
