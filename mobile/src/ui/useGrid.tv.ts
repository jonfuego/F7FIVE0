import { useWindowDimensions } from "react-native";

import { gridColumns as tvColumns, gridItemWidth as tvItemWidth, TV_GRID_GAP } from "@/tv/gridGeometry";

/** TV variant of the library grid geometry: as many posters per row as fit between the overscan margins
 * (six on a 1080p Google TV), each at least 180 dp wide, instead of the phone's 4-per-row maths. The
 * names match useGrid.ts so the shared library screens pick this up in the TV build unchanged. */
export const GRID_GAP = TV_GRID_GAP;

export function gridColumns(width: number, height: number): number {
  return tvColumns(width, height);
}

export function gridItemWidth(width: number, columns: number, _withRail = true): number {
  return tvItemWidth(width, columns);
}

export function useGrid(withRail = true): { columns: number; itemWidth: number } {
  const { width, height } = useWindowDimensions();
  const columns = gridColumns(width, height);
  return { columns, itemWidth: gridItemWidth(width, columns, withRail) };
}
