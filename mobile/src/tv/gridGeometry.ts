// Poster-grid geometry on the TV, without React: the same numbers useGrid.tv.ts and the TV hook use.
import { overscanInsets, TV_GRID_GAP, tvGridColumns, tvGridItemWidth } from "./layout";

export { TV_GRID_GAP };

export function gridColumns(width: number, height: number): number {
  return tvGridColumns(width, overscanInsets(width, height));
}

export function gridItemWidth(width: number, columns: number): number {
  return tvGridItemWidth(width, overscanInsets(width, 0), columns);
}
