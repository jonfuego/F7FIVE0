import React from "react";
import { ActivityIndicator, StyleSheet, Text, View } from "react-native";

import { colors, fonts, spacing } from "@/state/theme";
import { TVPressable } from "@/tv/TVPressable";
import { TV_CONTROL, TV_TYPE, TV_WIDTH } from "@/tv/tvTheme";

interface QueryStateProps<T> {
  isLoading: boolean;
  isError: boolean;
  data: T | undefined;
  onRetry?: () => void;
  isEmpty?: (data: T) => boolean;
  emptyTitle?: string;
  emptyMessage?: string;
  children: (data: T) => React.ReactNode;
}

/** TV variant of the loading / empty / error wrapper. Same rules as the phone's; the type is 14 sp and
 * up, and the Retry / Refresh button takes the remote's focus so an error never leaves it on nothing. */
export function QueryState<T>({
  isLoading,
  isError,
  data,
  onRetry,
  isEmpty,
  emptyTitle = "Nothing here yet",
  emptyMessage = "There's nothing to show on this screen right now.",
  children,
}: QueryStateProps<T>): React.ReactElement {
  if (isLoading && data === undefined) {
    return (
      <View key="qs-loading" style={styles.center} accessibilityRole="progressbar" accessibilityLabel="Loading">
        <ActivityIndicator size="large" color={colors.accent} />
        <Text style={styles.muted}>Loading…</Text>
      </View>
    );
  }

  if (isError && data === undefined) {
    return (
      <View key="qs-error" style={styles.center}>
        <Text style={styles.title}>Something went wrong</Text>
        <Text style={styles.muted}>We couldn&apos;t load this. Check your connection and try again.</Text>
        {onRetry ? <ActionButton label="Retry" onPress={onRetry} /> : null}
      </View>
    );
  }

  if (data === undefined) {
    return (
      <View key="qs-pending" style={styles.center}>
        <ActivityIndicator size="large" color={colors.accent} />
      </View>
    );
  }

  if (isEmpty && isEmpty(data)) {
    return (
      <View key="qs-empty" style={styles.center}>
        <Text style={styles.title}>{emptyTitle}</Text>
        <Text style={styles.muted}>{emptyMessage}</Text>
        {onRetry ? <ActionButton label="Refresh" onPress={onRetry} /> : null}
      </View>
    );
  }

  return <>{children(data)}</>;
}

function ActionButton({ label, onPress }: { label: string; onPress: () => void }): React.ReactElement {
  return (
    <TVPressable
      onPress={onPress}
      hasTVPreferredFocus
      accessibilityRole="button"
      accessibilityLabel={label}
      style={styles.retry}
      focusStyle={styles.retryFocused}
    >
      <Text style={styles.retryText}>{label}</Text>
    </TVPressable>
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: "center", justifyContent: "center", padding: spacing.xl, gap: spacing.md, backgroundColor: colors.background },
  title: { fontFamily: fonts.uiBold, fontSize: TV_TYPE.heading, color: colors.text, textAlign: "center" },
  muted: { fontFamily: fonts.ui, fontSize: TV_TYPE.body, color: colors.textMuted, textAlign: "center" },
  retry: { marginTop: spacing.md, minHeight: TV_CONTROL.button, minWidth: TV_WIDTH.retryButton, paddingHorizontal: spacing.lg, alignItems: "center", justifyContent: "center", backgroundColor: colors.accent, borderRadius: 999 },
  retryFocused: { backgroundColor: colors.hiveHover },
  retryText: { fontFamily: fonts.uiBold, fontSize: TV_TYPE.button, color: colors.onHive },
});
