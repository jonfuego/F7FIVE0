// The TV detail screens' decisions as pure data: what the first button says and where it goes. Play (or
// Resume) is always first, and Resume carries the saved position, so a half-watched title picks up where
// it stopped. No React, so jest covers it.
import type { Progress } from "@/api/types";
import type { ProgressMap } from "@/player/onDeck";

/** 1h 05m / 42m, the phone's wording. */
export function formatTime(sec: number): string {
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

/** Seconds to resume from: the saved position of an unfinished file, once past the first 30 s; else 0. */
export function resumeFor(progress: Pick<Progress, "position_sec" | "completed_at"> | null | undefined): number {
  return progress && !progress.completed_at && progress.position_sec > 30 ? progress.position_sec : 0;
}

export function playLabel(resumeAt: number): string {
  return resumeAt > 0 ? `Resume from ${formatTime(resumeAt)}` : "Play";
}

/** The player route; `?resume=` makes the player start there (and `0` starts from the beginning). */
export function playHref(fileId: string, resumeAt?: number): string {
  if (resumeAt === undefined) return `/watch/${fileId}`;
  return `/watch/${fileId}?resume=${Math.floor(resumeAt)}`;
}

export interface EpisodeLike {
  id: string;
  season_number: number;
  episode_number: number;
  title?: string | null;
  media_files: { id: string }[];
}

export function episodeCode(ep: Pick<EpisodeLike, "season_number" | "episode_number">): string {
  return `S${ep.season_number} E${ep.episode_number}`;
}

export interface ShowPrimary {
  label: string;
  fileId: string | null;
  href: string | null;
}

/** A show's first button: Resume the episode in progress, or Play the next unwatched one. With nothing
 * left to play there is no button target (the label says so). */
export function showPrimary(ep: EpisodeLike | null, progress: ProgressMap): ShowPrimary {
  const fileId = ep?.media_files[0]?.id ?? null;
  if (!ep || !fileId) return { label: "Nothing to play yet", fileId: null, href: null };
  const started = (progress[fileId]?.position_sec ?? 0) > 0;
  const name = `${episodeCode(ep)}${ep.title ? ` · ${ep.title}` : ""}`;
  return { label: `${started ? "Resume" : "Play"} ${name}`, fileId, href: playHref(fileId) };
}
