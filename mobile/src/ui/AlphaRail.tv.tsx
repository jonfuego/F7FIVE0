import React from "react";

import { alphaBucket, buildAlphaIndex } from "./alpha";

export { alphaBucket, buildAlphaIndex };

interface AlphaRailProps {
  active: Set<string>;
  onSelect: (letter: string) => void;
}

/** TV: the A-Z rail is a touch strip (26 tiny targets down the edge) and would be 27 remote stops in
 * the way of the grid, so it is not drawn. The grid stays in title order. */
export function AlphaRail(_props: AlphaRailProps): React.ReactElement | null {
  return null;
}
