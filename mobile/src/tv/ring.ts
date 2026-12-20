// The focus look every focusable thing on the TV shares: a small scale-up, a 3 dp white ring and a soft
// glow. The numbers are in ./tvTheme. The ring is always laid out (transparent at rest) so nothing
// shifts when focus arrives.
import type { ViewStyle } from "react-native";

import { colors } from "@/state/theme";
import { TV_RING_STYLE } from "./tvTheme";

export const TV_RING = {
  scale: TV_RING_STYLE.scale,
  width: TV_RING_STYLE.width,
  color: colors.focus,
  /** Hive-red glow behind a focused element (shadow colour is honoured by Android 9 and up). */
  glow: colors.accent,
} as const;

/** Scale + border + glow for an element that has (or lacks) the remote's focus. */
export function tvRing(focused: boolean): ViewStyle {
  return {
    transform: [{ scale: focused ? TV_RING.scale : 1 }],
    borderWidth: TV_RING.width,
    borderColor: focused ? TV_RING.color : "transparent",
    elevation: focused ? 6 : 0,
    shadowColor: TV_RING.glow,
    shadowOpacity: focused ? 0.8 : 0,
    shadowRadius: focused ? 8 : 0,
    shadowOffset: { width: 0, height: 0 },
  };
}

/** Ring for a TextInput or other element that already draws its own box. Same look, no scale. */
export function tvFieldRing(focused: boolean): { borderWidth: number; borderColor: string } {
  return {
    borderWidth: TV_RING.width,
    borderColor: focused ? TV_RING.color : "transparent",
  };
}
