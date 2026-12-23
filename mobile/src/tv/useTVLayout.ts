import { useWindowDimensions } from "react-native";

import { overscanInsets, tvGridColumns, tvGridItemWidth, type Insets } from "./layout";

export interface TVLayout {
  width: number;
  height: number;
  insets: Insets;
  columns: number;
  itemWidth: number;
}

/** The screen's overscan margins and poster-grid geometry, for the current window. TV code only. */
export function useTVLayout(): TVLayout {
  const { width, height } = useWindowDimensions();
  const insets = overscanInsets(width, height);
  const columns = tvGridColumns(width, insets);
  return { width, height, insets, columns, itemWidth: tvGridItemWidth(width, insets, columns) };
}
