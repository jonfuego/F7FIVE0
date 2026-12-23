// A region the remote can enter from any side and always land inside. Wraps TVFocusGuideView with
// autoFocus: the first visit goes to the child with hasTVPreferredFocus (else the first focusable),
// later visits return to the child that last held focus, and a region that empties out hands focus to
// a neighbour instead of dropping it. Use one per screen body, one around the nav bar, one per
// panel. `trap` keeps the remote inside (a modal panel).
import React from "react";
import { StyleSheet, TVFocusGuideView, type StyleProp, type ViewStyle } from "react-native";

export type TrapSide = "up" | "down" | "left" | "right";

interface TVFocusZoneProps {
  children: React.ReactNode;
  style?: StyleProp<ViewStyle>;
  trap?: readonly TrapSide[];
  autoFocus?: boolean;
}

export function TVFocusZone({ children, style, trap = [], autoFocus = true }: TVFocusZoneProps): React.ReactElement {
  return (
    <TVFocusGuideView
      autoFocus={autoFocus}
      trapFocusUp={trap.includes("up")}
      trapFocusDown={trap.includes("down")}
      trapFocusLeft={trap.includes("left")}
      trapFocusRight={trap.includes("right")}
      style={[styles.zone, style]}
    >
      {children}
    </TVFocusGuideView>
  );
}

const styles = StyleSheet.create({
  zone: { flex: 1 },
});

/** Decoration the remote must skip (a logo whose own tap handler would otherwise be a focus stop). */
export function TVNoFocus({ children, style }: { children: React.ReactNode; style?: StyleProp<ViewStyle> }): React.ReactElement {
  return (
    <TVFocusGuideView focusable={false} style={[{ flex: 0 }, style]}>
      {children}
    </TVFocusGuideView>
  );
}
