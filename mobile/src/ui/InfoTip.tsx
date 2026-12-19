import { Info } from "lucide-react-native";
import React from "react";
import { Alert } from "react-native";

import { colors } from "@/state/theme";
import { IconButton } from "./IconButton";

/** The app's tooltip: a small info icon next to a title or row. Press (or
 * select with the remote) to read ONE short sentence; screen readers get the
 * sentence as the button's label. Use it only for something a person could not
 * work out from the screen; everything else is deleted, not explained. */
export function InfoTip({ text }: { text: string }): React.ReactElement {
  return (
    <IconButton
      icon={Info}
      size={18}
      color={colors.textMuted}
      accessibilityLabel={text}
      onPress={() => Alert.alert(text)}
    />
  );
}
