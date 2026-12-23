// What the TV Home shows, as pure data: which rows exist, what is in them, where each item opens, what
// the details panel says when the remote lands on it, and where the remote starts. No React, so jest
// covers the ordering and the focus plan without a device.
import type { Album, ContinueWatchingItem, Movie, OnDeckItem, RecentItem, Series } from "@/api/types";

export type RailKey = "continue" | "recent" | "movies" | "shows" | "albums";

export interface RailItem {
  /** Unique within its row. */
  key: string;
  title: string;
  subtitle?: string | null;
  /** The details panel's second line (year, runtime, genres; or time left). */
  meta?: string | null;
  overview?: string | null;
  artPath?: string | null;
  /** The TV detail screen this opens (Play / Resume is its first button). */
  href: string;
  /** 0..1 watched fraction for a resume card. */
  progress?: number;
  positionSec?: number | null;
  durationSec?: number | null;
  /** Square cover (an album) rather than a 2:3 poster. */
  square?: boolean;
}

export interface Rail {
  key: RailKey;
  title: string;
  /** 16:9 resume cards instead of posters. */
  wide: boolean;
  items: RailItem[];
}

export interface HomeData {
  deck?: OnDeckItem[];
  continuing?: ContinueWatchingItem[];
  recent?: RecentItem[];
  movies?: Movie[];
  shows?: Series[];
  albums?: Album[];
}

/** How many titles a library row on Home holds; "See all" is the hub. */
export const LIBRARY_ROW_LIMIT = 30;

const movieHref = (id: string) => `/movies/movie/${id}`;
const showHref = (id: string) => `/movies/show/${id}`;
const albumHref = (id: string) => `/music/album/${id}`;

export function movieMeta(m: Pick<Movie, "year" | "runtime_min" | "genres">): string {
  return [m.year, m.runtime_min ? `${m.runtime_min} min` : null, ...(m.genres ?? []).slice(0, 2)].filter(Boolean).join(" · ");
}

function timeLeft(positionSec?: number | null, durationSec?: number | null): string | null {
  if (!durationSec || durationSec <= 0 || positionSec == null) return null;
  const m = Math.round(Math.max(0, durationSec - positionSec) / 60);
  if (m <= 0) return "Almost done";
  if (m < 60) return `${m} min left`;
  return `${Math.floor(m / 60)}h ${m % 60}m left`;
}

/** The detail screen for a Continue item. A podcast episode (phone and web only) has none. */
export function continueHref(it: ContinueWatchingItem): string | null {
  switch (it.kind) {
    case "movie":
      return movieHref(it.id);
    case "series":
      return showHref(it.id);
    case "album":
      return albumHref(it.id);
    case "music_video_release":
      return `/movies/mv-release/${it.id}`;
    default:
      return null;
  }
}

export function recentHref(it: RecentItem): string {
  if (it.kind === "movie") return movieHref(it.id);
  if (it.kind === "series") return showHref(it.id);
  if (it.kind === "album") return albumHref(it.id);
  return it.media_file_id ? `/watch/${it.media_file_id}` : movieHref(it.id);
}

export function buildRails(d: HomeData): Rail[] {
  const movieById = new Map((d.movies ?? []).map((m) => [m.id, m]));
  const showById = new Map((d.shows ?? []).map((s) => [s.id, s]));
  const overviewFor = (kind: string, id: string): string | null =>
    kind === "movie" ? movieById.get(id)?.overview ?? null : kind === "series" ? showById.get(id)?.overview ?? null : null;
  const metaFor = (kind: string, id: string, year?: number | null): string | null => {
    if (kind === "movie") {
      const m = movieById.get(id);
      return m ? movieMeta(m) : year ? String(year) : null;
    }
    return year ? String(year) : null;
  };

  // Continue: the next episode of each show in progress (On Deck) first, then what is half
  // watched; one card per file, and nothing a TV has no screen for.
  const seen = new Set<string>();
  const cont: RailItem[] = [];
  for (const it of d.deck ?? []) {
    if (seen.has(it.media_file_id)) continue;
    seen.add(it.media_file_id);
    cont.push({
      key: `deck-${it.id}-${it.episode_id}`,
      title: it.title,
      subtitle: it.subtitle,
      meta: timeLeft(it.position_sec, it.duration_sec) ?? `S${it.season_number} E${it.episode_number}`,
      overview: showById.get(it.id)?.overview ?? null,
      artPath: it.poster_path,
      href: showHref(it.id),
      positionSec: it.position_sec,
      durationSec: it.duration_sec,
    });
  }
  for (const it of d.continuing ?? []) {
    const href = continueHref(it);
    if (!href) continue;
    if (it.media_file_id) {
      if (seen.has(it.media_file_id)) continue;
      seen.add(it.media_file_id);
    }
    cont.push({
      key: `cw-${it.kind}-${it.id}`,
      title: it.title,
      subtitle: it.subtitle,
      meta: timeLeft(it.position_sec, it.duration_sec) ?? metaFor(it.kind, it.id, it.year),
      overview: overviewFor(it.kind, it.id),
      artPath: it.poster_path,
      href,
      positionSec: it.position_sec,
      durationSec: it.duration_sec,
      square: it.kind === "album",
    });
  }

  const recent: RailItem[] = (d.recent ?? []).map((it) => ({
    key: `r-${it.kind}-${it.id}`,
    title: it.title,
    subtitle: it.subtitle,
    meta: metaFor(it.kind, it.id, it.year),
    overview: overviewFor(it.kind, it.id),
    artPath: it.poster_path,
    href: recentHref(it),
    square: it.kind === "album",
  }));

  const movies: RailItem[] = (d.movies ?? []).slice(0, LIBRARY_ROW_LIMIT).map((m) => ({
    key: `m-${m.id}`,
    title: m.title,
    subtitle: m.year ? String(m.year) : null,
    meta: movieMeta(m),
    overview: m.overview ?? null,
    artPath: m.poster_path,
    href: movieHref(m.id),
  }));

  const shows: RailItem[] = (d.shows ?? []).slice(0, LIBRARY_ROW_LIMIT).map((s) => ({
    key: `s-${s.id}`,
    title: s.title,
    subtitle: s.year ? String(s.year) : null,
    meta: s.year ? String(s.year) : null,
    overview: s.overview ?? null,
    artPath: s.poster_path,
    href: showHref(s.id),
  }));

  const albums: RailItem[] = (d.albums ?? []).slice(0, LIBRARY_ROW_LIMIT).map((a) => ({
    key: `a-${a.id}`,
    title: a.title,
    subtitle: a.artist_name ?? null,
    meta: [a.artist_name, a.release_date?.slice(0, 4)].filter(Boolean).join(" · ") || null,
    overview: null,
    artPath: a.cover_path,
    href: albumHref(a.id),
    square: true,
  }));

  const rails: Rail[] = [
    { key: "continue", title: "Continue Watching", wide: true, items: cont },
    { key: "recent", title: "Recently Added", wide: false, items: recent },
    { key: "movies", title: "Movies", wide: false, items: movies },
    { key: "shows", title: "TV Shows", wide: false, items: shows },
    { key: "albums", title: "Albums", wide: false, items: albums },
  ];
  return rails.filter((r) => r.items.length > 0);
}

export interface FocusSpot {
  rail: RailKey;
  index: number;
}

/** Where the remote starts: the first card of the first row. One place only, so Home never has two
 * competing preferred-focus cards (and never none while anything is showing). */
export function initialFocus(rails: Rail[]): FocusSpot | null {
  const first = rails[0];
  return first ? { rail: first.key, index: 0 } : null;
}

/** The cards in the order the D-pad reaches them: row by row, left to right. */
export function focusOrder(rails: Rail[]): string[] {
  return rails.flatMap((r) => r.items.map((i) => `${r.key}:${i.key}`));
}

export interface ItemInfo {
  title: string;
  meta: string | null;
  overview: string | null;
}

/** What the details panel shows for the focused card. */
export function itemInfo(item: RailItem): ItemInfo {
  return {
    title: item.title,
    meta: item.meta ?? item.subtitle ?? null,
    overview: item.overview?.trim() ? item.overview.trim() : null,
  };
}

/** A one-value store the cards write to and the details panel reads, so moving the remote re-renders the
 * panel and nothing else. */
export interface InfoStore {
  get(): ItemInfo | null;
  set(info: ItemInfo | null): void;
  subscribe(listener: () => void): () => void;
}

export function createInfoStore(initial: ItemInfo | null = null): InfoStore {
  let value = initial;
  const listeners = new Set<() => void>();
  return {
    get: () => value,
    set(info) {
      if (value === info) return;
      value = info;
      for (const l of [...listeners]) l();
    },
    subscribe(l) {
      listeners.add(l);
      return () => {
        listeners.delete(l);
      };
    },
  };
}
