/** The Movies Genre button: its options, the saved pick, and what the button says. Pure, for jest. */
export const ALL_GENRES = "__all__";

export interface GenreOption {
  key: string;
  label: string;
}

/** All, then each genre once, sorted. */
export function genreOptions(genres: readonly string[]): GenreOption[] {
  const sorted = [...new Set(genres)].sort((a, b) => a.localeCompare(b));
  return [{ key: ALL_GENRES, label: "All" }, ...sorted.map((g) => ({ key: g, label: g }))];
}

/** A saved genre the library no longer has falls back to All. */
export function activeGenreKey(genres: readonly string[], saved: string): string {
  return genres.includes(saved) ? saved : ALL_GENRES;
}

/** "Genre", or "Genre: Action" once one is picked. */
export function genreButtonLabel(activeKey: string): string {
  return activeKey === ALL_GENRES ? "Genre" : `Genre: ${activeKey}`;
}
