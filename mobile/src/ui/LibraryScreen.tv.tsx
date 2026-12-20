import React from "react";
import { StyleSheet, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { colors } from "@/state/theme";
import { MarqueeHeader } from "./MarqueeHeader";
import { PageTitle } from "./PageTitle";

interface LibraryScreenProps {
  title: string;
  children: React.ReactNode;
}

/** TV variant of the stand-alone library page: the title, then the body. The tab scene supplies the
 * overscan margins, so the body adds no side padding of its own. */
export function LibraryScreen({ title, children }: LibraryScreenProps): React.ReactElement {
  return (
    <SafeAreaView style={styles.safe} edges={["left", "right"]}>
      <MarqueeHeader />
      <PageTitle>{title}</PageTitle>
      <View style={styles.body}>{children}</View>
    </SafeAreaView>
  );
}

/** Body padding shared by library content embedded in a hub: none on TV (see above). */
export const libraryBody = StyleSheet.create({
  pad: { flex: 1 },
});

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  body: { flex: 1 },
});
