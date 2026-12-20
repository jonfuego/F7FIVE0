import { Tabs } from "expo-router";
import React from "react";
import { View } from "react-native";

import { colors } from "@/state/theme";
import { TV_TABS_BACK_BEHAVIOR } from "@/tv/backPolicy";
import { TVNavBar } from "@/tv/TVNavBar";
import { useTVLayout } from "@/tv/useTVLayout";
import { MiniPlayer } from "@/ui/MiniPlayer";
import { isTabVisible } from "./tabs";

/** Android TV navigation (spec F): Home, Music, Movies & Shows and Search as a top bar the remote
 * can reach (src/tv/TVNavBar). Only the tabs in TV_TABS exist on the bar: the Account tab (requests,
 * sessions, downloads) and any tab added for the phone stay off the big screen. Back steps through the
 * tabs in the order they were visited (backBehavior "history") and only leaves the app from Home. The
 * mini player sits under the screen, where the remote can reach it with Down. Every tab screen is drawn
 * inside the overscan margins (5%, at least 48 dp across and 27 dp down), so no row starts on a cropped edge. */
export default function TvTabsLayout(): React.ReactElement {
  const { insets } = useTVLayout();
  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <Tabs
        backBehavior={TV_TABS_BACK_BEHAVIOR}
        tabBar={(props) => <TVNavBar {...props} />}
        screenOptions={({ route }) => ({
          headerShown: false,
          tabBarPosition: "top",
          sceneStyle: { backgroundColor: colors.background, paddingHorizontal: insets.h, paddingBottom: insets.v / 2 },
          // Not in TV_TABS: no button, so nothing on the big screen links to it.
          ...(isTabVisible(route.name, true) ? {} : { tabBarButton: () => null }),
        })}
      >
        <Tabs.Screen name="index" options={{ title: "Home" }} />
        <Tabs.Screen name="music" options={{ title: "Music" }} />
        <Tabs.Screen name="movies" options={{ title: "Movies & Shows" }} />
        <Tabs.Screen name="search" options={{ title: "Search" }} />
      </Tabs>
      <MiniPlayer />
    </View>
  );
}
