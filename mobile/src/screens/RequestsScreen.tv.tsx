import React from "react";
import { StyleSheet, Text, View } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { TV_TYPE } from "@/tv/layout";
import { Screen } from "@/ui/Screen";

/** TV build: media requests are a phone/web feature (spec F: no requests or
 * admin on TV). The route still exists because both builds share app/, so the
 * TV bundle renders this notice instead of the request UI. */
export default function TvRequestsUnavailable(): React.ReactElement {
  return (
    <Screen title="Requests">
      <View style={styles.box}>
        <Text style={styles.heading}>Not on TV</Text>
        <Text style={styles.body}>Request new titles from the F7FIVE0 app on your phone or the web.</Text>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  box: { flex: 1, alignItems: "center", justifyContent: "center", gap: spacing.md },
  heading: { fontFamily: fonts.uiBold, fontSize: TV_TYPE.heading, color: colors.text },
  body: { fontFamily: fonts.ui, fontSize: TV_TYPE.body, color: colors.textMuted, textAlign: "center" },
});
