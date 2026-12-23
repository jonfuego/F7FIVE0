import type { LucideIcon } from "lucide-react-native";
import React from "react";
import { StyleSheet } from "react-native";

import { colors, radius } from "@/state/theme";
import { TVPressable } from "@/tv/TVPressable";
import { TV_CONTROL } from "@/tv/tvTheme";
import { Icon } from "./Icon";

interface IconButtonProps {
  icon: LucideIcon;
  onPress: () => void;
  accessibilityLabel: string;
  size?: number;
  color?: string;
  disabled?: boolean;
  fill?: boolean;
  square?: boolean;
  diameter?: number;
  outlined?: boolean;
  hasTVPreferredFocus?: boolean;
}

const TV_BUTTON = TV_CONTROL.icon;

/** TV variant of the icon button: 40 dp or larger, and a ring plus a lighter fill when the remote is
 * on it. Every icon-only control reaches the remote through this. */
export function IconButton({
  icon,
  onPress,
  accessibilityLabel,
  size = TV_CONTROL.iconGlyph,
  color = colors.text,
  disabled,
  fill,
  square,
  diameter,
  outlined,
  hasTVPreferredFocus,
}: IconButtonProps): React.ReactElement {
  const box = Math.max(diameter ?? TV_BUTTON, TV_BUTTON);
  return (
    <TVPressable
      onPress={onPress}
      disabled={disabled}
      hasTVPreferredFocus={hasTVPreferredFocus}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      style={[
        styles.btn,
        { width: box, height: box, minWidth: box, minHeight: box },
        square && styles.square,
        outlined && styles.outlined,
        disabled && styles.disabled,
      ]}
      focusStyle={styles.focused}
    >
      {({ focused }) => (
        <Icon icon={icon} size={Math.max(size, TV_CONTROL.iconGlyph)} color={outlined && focused ? colors.accent : color} fill={fill} />
      )}
    </TVPressable>
  );
}

const styles = StyleSheet.create({
  btn: { alignItems: "center", justifyContent: "center", borderRadius: radius.pill },
  square: { borderRadius: radius.md },
  outlined: { backgroundColor: "transparent" },
  disabled: { opacity: 0.35 },
  focused: { backgroundColor: colors.surfaceAlt },
});
