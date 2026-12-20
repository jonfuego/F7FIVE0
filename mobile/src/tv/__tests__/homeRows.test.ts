import type { Album, ContinueWatchingItem, Movie, OnDeckItem, RecentItem, Series } from "@/api/types";
import {
  buildRails,
  continueHref,
  createInfoStore,
  focusOrder,
  initialFocus,
  itemInfo,
  LIBRARY_ROW_LIMIT,
  movieMeta,
  recentHref,
} from "../homeRows";

const movie = (id: string, over: Partial<Movie> = {}): Movie => ({ id, title: `Movie ${id}`, year: 2001, runtime_min: 121, genres: ["Drama", "War", "Epic"], overview: `About ${id}`, poster_path: `/p/${id}`, ...over });
const show = (id: string, over: Partial<Series> = {}): Series => ({ id, title: `Show ${id}`, year: 1999, overview: `Show ${id} story`, poster_path: `/s/${id}`, ...over });
const album = (id: string, over: Partial<Album> = {}): Album => ({ id, artist_id: "a1", artist_name: "Band", title: `Album ${id}`, release_date: "2010-05-01", cover_path: `/c/${id}`, ...over });
const deckItem = (id: string, file: string): OnDeckItem => ({
  kind: "episode",
  id,
  episode_id: `e-${id}`,
  media_file_id: file,
  title: `Show ${id}`,
  subtitle: "S2E4 · Hello",
  season_number: 2,
  episode_number: 4,
  poster_path: `/s/${id}`,
  position_sec: 600,
  duration_sec: 2700,
  updated_at: "2026-12-01T00:00:00Z",
});
const cw = (kind: string, id: string, file: string | null, over: Partial<ContinueWatchingItem> = {}): ContinueWatchingItem => ({
  kind,
  id,
  media_file_id: file,
  title: `${kind} ${id}`,
  position_sec: 1200,
  duration_sec: 7200,
  poster_path: `/x/${id}`,
  ...over,
});

describe("Home rows", () => {
  it("lists Continue, Recently Added, then a row per library, in that order", () => {
    const rails = buildRails({
      deck: [deckItem("1", "f1")],
      continuing: [cw("movie", "m1", "f2")],
      recent: [{ kind: "movie", id: "m2", title: "New", poster_path: "/n" } as RecentItem],
      movies: [movie("m1")],
      shows: [show("1")],
      albums: [album("a1")],
    });
    expect(rails.map((r) => r.key)).toEqual(["continue", "recent", "movies", "shows", "albums"]);
    expect(rails.map((r) => r.title)).toEqual(["Continue Watching", "Recently Added", "Movies", "TV Shows", "Albums"]);
    expect(rails[0].wide).toBe(true);
    expect(rails.slice(1).every((r) => !r.wide)).toBe(true);
  });

  it("leaves out a row with nothing in it", () => {
    const rails = buildRails({ movies: [movie("m1")], shows: [], albums: undefined });
    expect(rails.map((r) => r.key)).toEqual(["movies"]);
    expect(buildRails({})).toEqual([]);
  });

  it("puts the next episode of a show in progress first, and shows each file once", () => {
    const rails = buildRails({
      deck: [deckItem("1", "f1"), deckItem("1", "f1")],
      continuing: [cw("series", "1", "f1"), cw("movie", "m1", "f9")],
      shows: [show("1")],
    });
    const items = rails[0].items;
    expect(items.map((i) => i.key)).toEqual(["deck-1-e-1", "cw-movie-m1"]);
    expect(items[0].href).toBe("/movies/show/1");
    expect(items[0].meta).toBe("35 min left");
    expect(items[0].overview).toBe("Show 1 story");
  });

  it("leaves out a podcast episode, which has no TV screen", () => {
    const rails = buildRails({ continuing: [cw("podcast_episode", "p1", "f1"), cw("movie", "m1", "f2")] });
    expect(rails[0].items.map((i) => i.key)).toEqual(["cw-movie-m1"]);
  });

  it("every card opens a detail screen, not the player (Play or Resume is that screen's first button)", () => {
    expect(continueHref(cw("movie", "m1", "f"))).toBe("/movies/movie/m1");
    expect(continueHref(cw("series", "s1", "f"))).toBe("/movies/show/s1");
    expect(continueHref(cw("album", "a1", "f"))).toBe("/music/album/a1");
    expect(continueHref(cw("music_video_release", "r1", "f"))).toBe("/movies/mv-release/r1");
    expect(continueHref(cw("podcast_episode", "p1", "f"))).toBeNull();
    expect(recentHref({ kind: "movie", id: "m", title: "t" } as RecentItem)).toBe("/movies/movie/m");
    expect(recentHref({ kind: "series", id: "s", title: "t" } as RecentItem)).toBe("/movies/show/s");
    expect(recentHref({ kind: "album", id: "a", title: "t" } as RecentItem)).toBe("/music/album/a");
    const rails = buildRails({ movies: [movie("m1")], shows: [show("s1")], albums: [album("a1")] });
    expect(rails.flatMap((r) => r.items.map((i) => i.href))).toEqual(["/movies/movie/m1", "/movies/show/s1", "/music/album/a1"]);
    expect(rails.flatMap((r) => r.items).every((i) => !i.href.startsWith("/watch/"))).toBe(true);
  });

  it("caps a library row at 30 titles", () => {
    const many = Array.from({ length: 80 }, (_, i) => movie(`m${i}`));
    expect(LIBRARY_ROW_LIMIT).toBe(30);
    expect(buildRails({ movies: many })[0].items).toHaveLength(30);
  });
});

describe("the details panel", () => {
  it("shows a movie's year, runtime and two genres, and its overview", () => {
    expect(movieMeta(movie("m1"))).toBe("2001 · 121 min · Drama · War");
    const [, , row] = [null, null, buildRails({ movies: [movie("m1")] })[0]];
    expect(itemInfo(row.items[0])).toEqual({ title: "Movie m1", meta: "2001 · 121 min · Drama · War", overview: "About m1" });
  });

  it("falls back to the subtitle when there is no meta, and drops a blank overview", () => {
    expect(itemInfo({ key: "k", title: "T", subtitle: "Sub", href: "/x", overview: "  " })).toEqual({ title: "T", meta: "Sub", overview: null });
  });

  it("a Recently Added movie takes its details from the Movies list", () => {
    const rails = buildRails({ recent: [{ kind: "movie", id: "m1", title: "New" } as RecentItem], movies: [movie("m1")] });
    expect(rails[0].items[0].overview).toBe("About m1");
    expect(rails[0].items[0].meta).toBe("2001 · 121 min · Drama · War");
  });

  it("the store tells its listeners only when the value changes, and stops after unsubscribe", () => {
    const s = createInfoStore();
    let n = 0;
    const off = s.subscribe(() => (n += 1));
    const a = { title: "A", meta: null, overview: null };
    s.set(a);
    s.set(a);
    expect(n).toBe(1);
    expect(s.get()).toBe(a);
    off();
    s.set({ title: "B", meta: null, overview: null });
    expect(n).toBe(1);
  });
});

describe("where the remote starts and how it walks", () => {
  const rails = buildRails({
    deck: [deckItem("1", "f1")],
    recent: [{ kind: "movie", id: "m2", title: "New" } as RecentItem, { kind: "series", id: "s2", title: "Newer" } as RecentItem],
    movies: [movie("m1")],
  });

  it("starts on the first card of the first row, and nowhere else", () => {
    expect(initialFocus(rails)).toEqual({ rail: "continue", index: 0 });
    const noContinue = buildRails({ movies: [movie("m1")], albums: [album("a1")] });
    expect(initialFocus(noContinue)).toEqual({ rail: "movies", index: 0 });
  });

  it("never starts on nothing while anything is showing, and says nothing when nothing is", () => {
    expect(initialFocus(buildRails({ albums: [album("a1")] }))).not.toBeNull();
    expect(initialFocus([])).toBeNull();
  });

  it("reaches the cards row by row, left to right", () => {
    expect(focusOrder(rails)).toEqual(["continue:deck-1-e-1", "recent:r-movie-m2", "recent:r-series-s2", "movies:m-m1"]);
  });
});
