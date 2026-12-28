// Placement for the room bar's per-member menu (the ⋯ button). The room bar sits
// at the bottom of the watch page, so the menu opens UP by default and flips down
// only when there is no room above; it is always clamped inside the viewport.
// Same rule as the player track menu (menu-position.ts), kept apart from the
// component so node:test covers it (room-menu.test.ts).

import { placeMenu, type PlaceMenuResult, type Rect } from "./menu-position.ts";

/** Where the menu opens before it has been measured (CSS only, no JS needed). */
export const ROOM_MENU_DEFAULT_PLACEMENT = "up" as const;

export function placeRoomMemberMenu(
  anchor: Rect,
  size: { width: number; height: number },
  viewport: { width: number; height: number },
): PlaceMenuResult {
  return placeMenu({ anchor, size, viewport, prefer: ROOM_MENU_DEFAULT_PLACEMENT, gap: 4, margin: 8 });
}
