// Back on the TV, as pure rules. Back always goes up exactly one level and never leaves the app from
// a nested screen: the innermost open layer (an options panel, the player's controls, a collection
// opened inside its list, a hub's grid opened from its landing) closes first; when no layer is open
// the key falls through to the navigator, which pops one screen (or, at a tab root, steps back
// through the tabs visited, and only exits from Home).
import { TV_TABS } from "@/screens/tabs";

export interface BackLayer {
  /** Name for tests and logs. */
  name: string;
  /** True while this layer is showing and a Back should close it. */
  active: boolean;
  close: () => void;
}

export interface BackResult {
  handled: boolean;
  layer?: string;
}

/** Layers are listed innermost first. Closes the first active one; `handled: false` means "let the
 * navigator go back". */
export function resolveBack(layers: BackLayer[]): BackResult {
  for (const layer of layers) {
    if (layer.active) {
      layer.close();
      return { handled: true, layer: layer.name };
    }
  }
  return { handled: false };
}

/** Tabs back-navigation on the TV: stepping back replays the tabs in the order they were visited, so
 * Back from a tab root returns to the tab you came from, and only Home (visited first) exits. */
export const TV_TABS_BACK_BEHAVIOR = "history" as const;

export const TV_TAB_LABELS: Record<string, string> = {
  index: "Home",
  music: "Music",
  movies: "Movies & Shows",
  search: "Search",
};

export interface TvNavItem {
  route: string;
  label: string;
}

/** The nav bar's items in bar order, for the routes the navigator has. Routes not in TV_TABS (the
 * phone's Podcasts and Account) never get a button, and a TV tab the navigator lacks is skipped. */
export function tvNavItems(routeNames: readonly string[]): TvNavItem[] {
  return TV_TABS.filter((name) => routeNames.includes(name)).map((route) => ({
    route,
    label: TV_TAB_LABELS[route] ?? route,
  }));
}

/** The item a horizontal move lands on, or the same one at either end (focus never leaves the bar
 * sideways, so the remote cannot slide off into nothing). */
export function neighbourNavItem(items: readonly TvNavItem[], index: number, dir: "left" | "right"): number {
  const next = index + (dir === "left" ? -1 : 1);
  return Math.min(items.length - 1, Math.max(0, next));
}
