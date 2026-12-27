// An episode's state for the person looking at it, and the words for it.
// The server sends the caller's own state with every episode (progress is per
// user): new, in progress with a position, or played.
//
// Pure, so node:test covers it (podcast-state.test.ts).

import { formatDuration } from "./format.ts";

export type EpisodeState =
  | { kind: "new" }
  | { kind: "in_progress"; position_sec: number }
  | { kind: "played" };

/** "New", "Played", "50 min left", "1 hr 20 min left", or "Resume at 10:00"
 *  when the length is not known. */
export function episodeStateLabel(state: EpisodeState, durationSec?: number | null): string {
  if (state.kind === "new") return "New";
  if (state.kind === "played") return "Played";
  if (durationSec == null || !(durationSec > 0)) {
    return `Resume at ${formatDuration(state.position_sec)}`;
  }
  const leftMin = Math.max(1, Math.ceil(Math.max(0, durationSec - state.position_sec) / 60));
  if (leftMin < 60) return `${leftMin} min left`;
  const hours = Math.floor(leftMin / 60);
  const rest = leftMin % 60;
  return rest ? `${hours} hr ${rest} min left` : `${hours} hr left`;
}

/** 0 to 1: how far through an episode the person is. */
export function progressFraction(state: EpisodeState, durationSec?: number | null): number {
  if (state.kind === "played") return 1;
  if (state.kind === "new") return 0;
  if (durationSec == null || !(durationSec > 0)) return 0;
  return Math.min(1, Math.max(0, state.position_sec / durationSec));
}

export function isFinished(state: EpisodeState): boolean {
  return state.kind === "played";
}

/** What an In progress row calls its episode: "S2 E14 · Title", "E14 · Title" or
 *  just the title. A title that already starts with its own number
 *  ("Episode 14: ...", "#14 ...") is left alone. Same rule as the phone app. */
export function episodeLabel(ep: { title: string; season?: number | null; episode?: number | null }): string {
  const title = ep.title.trim();
  const n = ep.episode ?? null;
  if (n == null) return title || "Episode";
  const lead = /^(?:s\d+\s*)?(?:e|ep|episode)?\.?\s*#?\s*(\d+)\b/i.exec(title);
  if (lead && Number(lead[1]) === n) return title;
  const tag = ep.season != null ? `S${ep.season} E${n}` : `E${n}`;
  return title ? `${tag} \u00b7 ${title}` : tag;
}

/** Where a tap on an In progress row goes: the episode on its show page. */
export function podcastEpisodePath(podcastId: string, episodeId: string): string {
  return `/podcasts/${encodeURIComponent(podcastId)}?episode=${encodeURIComponent(episodeId)}`;
}

/** The In progress list without one episode (after Mark listened). */
export function withoutEpisode<T extends { id: string }>(episodes: readonly T[], id: string): T[] {
  return episodes.filter((e) => e.id !== id);
}

/** One page of a show, plus the one episode a link asked for, if any. */
export function podcastShowRequest(id: string, limit: number, offset: number, episode?: string | null): string {
  const base = `/api/library/podcasts/${encodeURIComponent(id)}?limit=${limit}&offset=${offset}`;
  return episode ? `${base}&episode=${encodeURIComponent(episode)}` : base;
}

/** The server also sends the linked episode (`focus`) wherever it sits. One older
 *  than the pages loaded so far is listed after them, so the page can scroll to it. */
export function withFocusEpisode<T extends { id: string }>(episodes: readonly T[], focus?: T | null): T[] {
  if (!focus || episodes.some((e) => e.id === focus.id)) return [...episodes];
  return [...episodes, focus];
}
