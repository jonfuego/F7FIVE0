// The Movies page's genre filter: the list, the saved pick, and what the one button says.
export const ALL_GENRES = "All";

/** All, then every genre in the library, sorted. */
export function genreOptions(movies: ReadonlyArray<{ genres?: string[] | null }> | null | undefined): string[] {
  const set = new Set<string>();
  movies?.forEach((m) => {
    m.genres?.forEach((g) => {
      if (g && typeof g === "string") set.add(g);
    });
  });
  return [ALL_GENRES, ...Array.from(set).sort()];
}

/** A saved genre the library no longer has falls back to All. */
export function activeGenreFor(options: readonly string[], saved: string | null | undefined): string {
  return saved && options.includes(saved) ? saved : ALL_GENRES;
}

/** "Genre", or "Genre: Action" once one is picked. */
export function genreButtonLabel(active: string): string {
  return active === ALL_GENRES ? "Genre" : `Genre: ${active}`;
}
