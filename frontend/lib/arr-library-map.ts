// Admin > Radarr, Sonarr, Lidarr: which library each root folder of an app belongs to
// (GET and PUT /api/admin/arr/<app>/library-map). Pure helpers, kept apart from the
// React component so node:test can cover them (arr-library-map.test.ts).

export type ArrLibraryChoice = { id: string; name: string };
export type ArrRootChoice = { path: string; library_id: string | null; from_app: boolean };
export type ArrLibraryMap = {
  app: string;
  label: string;
  kind: string;
  libraries: ArrLibraryChoice[];
  roots: ArrRootChoice[];
  error: string | null;
};

/** The picker is only worth showing when there is a real choice: two or more libraries of the app's kind
 * (with one, every record lands in it) and at least one root folder to choose for. */
export function wantsChoice(map: ArrLibraryMap | null | undefined): boolean {
  return !!map && Array.isArray(map.libraries) && Array.isArray(map.roots) && map.libraries.length >= 2 && map.roots.length > 0;
}

/** The map with one root's choice replaced (null clears it); the rest is left as it is. */
export function withChoice(map: ArrLibraryMap, path: string, libraryId: string | null): ArrLibraryMap {
  return { ...map, roots: map.roots.map((r) => (r.path === path ? { ...r, library_id: libraryId } : r)) };
}

/** How many roots still have no library chosen. */
export function unchosenCount(map: ArrLibraryMap): number {
  return map.roots.filter((r) => r.library_id === null).length;
}
