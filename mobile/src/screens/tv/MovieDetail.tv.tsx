import { useLocalSearchParams, useRouter } from "expo-router";
import { Check, Play, RotateCcw } from "lucide-react-native";
import React from "react";

import { markUnwatched, markWatched } from "@/api/media";
import { personName } from "@/api/types";
import { useMovie, useProgress } from "@/api/queries";
import { useApi } from "@/state/auth";
import { invalidateWatchState } from "@/state/query";
import { movieMeta } from "@/tv/homeRows";
import { playHref, playLabel, resumeFor } from "@/tv/detailModel";
import { TVAction, TVDetail } from "@/tv/TVDetail";
import { QueryState } from "@/ui/QueryState";
import { Screen } from "@/ui/Screen";

/** TV movie detail: key art, facts and overview, then Play (or Resume from where it stopped) as the first
 * button with the remote already on it, From beginning when there is a place to resume from, and Mark
 * watched / unwatched. Back returns to whatever opened it. */
export default function TvMovieDetail(): React.ReactElement {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const api = useApi();
  const movie = useMovie(id ?? "");
  const fileId = movie.data?.media_files?.[0]?.id ?? "";
  const progress = useProgress(fileId);
  const watched = !!progress.data?.completed_at;

  const toggleWatched = async () => {
    if (!fileId) return;
    if (watched) await markUnwatched(api, fileId).catch(() => {});
    else await markWatched(api, fileId).catch(() => {});
    void progress.refetch();
    invalidateWatchState();
  };

  return (
    <Screen padded={false}>
      <QueryState isLoading={movie.isLoading} isError={movie.isError} data={movie.data} onRetry={movie.refetch}>
        {(m) => {
          const resumeAt = resumeFor(progress.data);
          const credits = [
            m.directors && m.directors.length > 0 ? { label: "DIRECTED BY", text: m.directors.map(personName).filter(Boolean).join(", ") } : null,
            m.cast && m.cast.length > 0 ? { label: "CAST", text: m.cast.slice(0, 8).map(personName).filter(Boolean).join(", ") } : null,
          ].filter((c): c is { label: string; text: string } => c !== null);
          return (
            <TVDetail
              backdropPath={m.backdrop_path}
              posterPath={m.poster_path}
              title={m.title}
              facts={movieMeta(m)}
              tagline={m.tagline}
              overview={m.overview}
              credits={credits}
              actions={
                fileId ? (
                  <>
                    <TVAction
                      preferred
                      primary
                      icon={Play}
                      label={playLabel(resumeAt)}
                      onPress={() => router.push(playHref(fileId, resumeAt || undefined))}
                    />
                    {resumeAt ? <TVAction icon={RotateCcw} label="From beginning" onPress={() => router.push(playHref(fileId, 0))} /> : null}
                    <TVAction icon={Check} label={watched ? "Mark unwatched" : "Mark watched"} onPress={() => void toggleWatched()} />
                  </>
                ) : (
                  <TVAction preferred label="No playable file yet" onPress={() => router.back()} />
                )
              }
            />
          );
        }}
      </QueryState>
    </Screen>
  );
}
