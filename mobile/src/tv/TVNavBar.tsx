// The TV's top navigation: the wordmark, then one button per TV tab. Replaces the phone's bottom tab
// bar, which a remote cannot reach from a row of posters. The bar is one focus zone, so Up from any
// row lands on it (on the tab last used), Down goes back to the row, and Left / Right stop at the
// ends instead of sliding off.
import type { BottomTabBarProps } from "@react-navigation/bottom-tabs";
import { Film, Home, Music, Search } from "lucide-react-native";
import React from "react";
import { StyleSheet, Text, View } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { useRoom } from "@/room/RoomContext";
import { inviteCount, LABELS } from "@/room/roomLabels";
import { HiveWordmark } from "@/ui/HiveWordmark";
import { Icon } from "@/ui/Icon";
import { tvNavItems } from "./backPolicy";
import { TVNoFocus, TVFocusZone } from "./TVFocusZone";
import { TVPressable } from "./TVPressable";
import { TV_CONTROL, TV_TYPE } from "./tvTheme";
import { useTVLayout } from "./useTVLayout";

const ICONS = { index: Home, music: Music, movies: Film, search: Search } as const;

export function TVNavBar({ state, navigation }: BottomTabBarProps): React.ReactElement {
  const { insets } = useTVLayout();
  const items = tvNavItems(state.routes.map((r) => r.name));
  const activeName = state.routes[state.index]?.name;
  // Watch Together invites waiting (the banner on Home has Join / Decline).
  const room = useRoom();
  const invites = room.enabled ? inviteCount(room.view.invites.length) : null;
  return (
    <TVFocusZone style={styles.zone}>
      <View style={[styles.bar, { paddingHorizontal: insets.h, paddingTop: insets.v }]}>
        <TVNoFocus>
          <HiveWordmark height={TV_CONTROL.logo} />
        </TVNoFocus>
        {invites ? (
          <TVNoFocus>
            <Text style={styles.invites} accessibilityLabel={`${LABELS.invites}, ${invites}`}>
              {`${LABELS.invites} ${invites}`}
            </Text>
          </TVNoFocus>
        ) : null}
        <TVFocusZone trap={["left", "right"]} style={styles.items}>
          {items.map((it) => {
            const route = state.routes.find((r) => r.name === it.route);
            const on = it.route === activeName;
            return (
              <TVPressable
                key={it.route}
                accessibilityRole="tab"
                accessibilityLabel={it.label}
                accessibilityState={{ selected: on }}
                onPress={() => {
                  if (!route) return;
                  const evt = navigation.emit({ type: "tabPress", target: route.key, canPreventDefault: true });
                  if (!on && !evt.defaultPrevented) navigation.navigate(route.name, route.params);
                }}
                style={[styles.item, on && styles.itemOn]}
                focusStyle={styles.itemFocus}
              >
                <Icon icon={ICONS[it.route as keyof typeof ICONS] ?? Home} size={TV_CONTROL.navIcon} color={on ? colors.onHive : colors.text} />
                <Text style={[styles.label, on && styles.labelOn]} numberOfLines={1}>
                  {it.label}
                </Text>
              </TVPressable>
            );
          })}
        </TVFocusZone>
      </View>
    </TVFocusZone>
  );
}

const styles = StyleSheet.create({
  zone: { flex: 0 },
  bar: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingBottom: spacing.sm,
    backgroundColor: colors.background,
  },
  items: { flex: 0, flexShrink: 0, flexDirection: "row", alignItems: "center", gap: spacing.sm },
  item: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    flexShrink: 0,
    minHeight: TV_CONTROL.nav,
    paddingHorizontal: spacing.md,
    borderRadius: 999,
    backgroundColor: colors.surface,
  },
  itemOn: { backgroundColor: colors.accent },
  itemFocus: { backgroundColor: colors.surfaceHi },
  label: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.nav, color: colors.text },
  labelOn: { color: colors.onHive },
  invites: { fontFamily: fonts.uiSemiBold, fontSize: TV_TYPE.nav, color: colors.accent },
});
