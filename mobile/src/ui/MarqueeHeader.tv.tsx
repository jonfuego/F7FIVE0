import React from "react";

interface MarqueeHeaderProps {
  section?: string;
  search?: boolean;
}

/** TV variant of the marquee header (resolved only in the EXPO_TV build via metro.config.js). The TV's
 * top bar (src/tv/TVNavBar) already carries the wordmark and a Search tab, so the screens that borrow
 * this header from the phone draw nothing here: no second wordmark, no second Search button, and no
 * dead focus stop above the first row. Same props as the phone header so callers don't change. */
export function MarqueeHeader(_props: MarqueeHeaderProps): React.ReactElement | null {
  return null;
}
