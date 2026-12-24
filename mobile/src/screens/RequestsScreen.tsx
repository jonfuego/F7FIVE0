import { useFocusEffect } from "expo-router";
import React, { useCallback, useState } from "react";
import { ActivityIndicator, Alert, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";

import { ApiError } from "@/api/client";
import {
  approveRequest, createRequest, denyRequest, readNotifications,
  requestErrorDetail, retryRequestSearch, searchRequests,
} from "@/api/media";
import { useAdminRequests, useMe, useMyRequests, useNotifications } from "@/api/queries";
import type { MediaRequest, RequestSearchResult } from "@/api/types";
import { adminQueueRows, canModerateRequest, requestFailureMessage, visibleRequestSections } from "./requestUi";
import { useApi } from "@/state/auth";
import { colors, fonts, MIN_TOUCH, radius, spacing, typography } from "@/state/theme";
import { QueryState } from "@/ui/QueryState";
import { Screen } from "@/ui/Screen";

const STATUS_COLOR: Record<string, string> = {
  pending: colors.accent,
  approved: "#22c55e",
  stuck: colors.danger,
  available: "#22c55e",
  denied: colors.danger,
};

export default function RequestsScreen(): React.ReactElement {
  const api = useApi();
  const requests = useMyRequests();
  const me = useMe();
  const role = me.data?.role;
  const admin = useAdminRequests(role === "admin");
  const notifications = useNotifications();
  const [acting, setActing] = useState<string | null>(null);

  // Coming back to this screen shows approvals, denials and new notifications
  // without restarting the app.
  const isAdmin = role === "admin";
  useFocusEffect(
    useCallback(() => {
      void requests.refetch();
      void notifications.refetch();
      if (isAdmin) void admin.refetch();
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [isAdmin]),
  );

  const action = async (r: MediaRequest, kind: "approve" | "deny" | "retry") => {
    setActing(r.id);
    try {
      if (kind === "approve") await approveRequest(api, r.id);
      if (kind === "deny") await denyRequest(api, r.id);
      if (kind === "retry") await retryRequestSearch(api, r.id);
      await Promise.all([admin.refetch(), requests.refetch()]);
    } catch (e) {
      const detail = requestErrorDetail(e);
      Alert.alert("Request action failed", requestFailureMessage(detail, e instanceof ApiError ? e.status : undefined));
    } finally {
      setActing(null);
    }
  };
  const [kind, setKind] = useState<"movie" | "series">("movie");
  const [q, setQ] = useState("");
  const [results, setResults] = useState<RequestSearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [requested, setRequested] = useState<Set<string>>(new Set());

  const runSearch = async () => {
    if (!q.trim()) return;
    setSearching(true);
    try {
      setResults(await searchRequests(api, kind, q.trim()));
    } catch (e) {
      Alert.alert("Search failed", e instanceof Error ? e.message : "Please try again.");
    } finally {
      setSearching(false);
    }
  };

  const request = async (r: RequestSearchResult) => {
    try {
      await createRequest(api, r, kind);
      setRequested((prev) => new Set(prev).add(r.external_id));
      void requests.refetch();
    } catch (e) {
      const detail = e instanceof ApiError && e.status === 409 ? requestErrorDetail(e) : undefined;
      if (detail === "already_requested") {
        // Someone (maybe you) already asked for it: show it as Requested.
        setRequested((prev) => new Set(prev).add(r.external_id));
        void requests.refetch();
        return;
      }
      if (detail === "requests_disabled") {
        Alert.alert("Request failed", "Requests are turned off on this server.");
        return;
      }
      Alert.alert("Request failed", requestFailureMessage(requestErrorDetail(e), e instanceof ApiError ? e.status : undefined));
    }
  };

  return (
    <Screen title="Requests">
      <ScrollView keyboardShouldPersistTaps="handled">
        <View style={styles.kindRow}>
          {(["movie", "series"] as const).map((k) => (
            <Pressable
              key={k}
              accessibilityRole="button"
              accessibilityState={{ selected: k === kind }}
              onPress={() => setKind(k)}
              style={[styles.chip, k === kind && styles.chipActive]}
            >
              <Text style={[styles.chipText, k === kind && styles.chipTextActive]}>
                {k === "movie" ? "Movie" : "TV"}
              </Text>
            </Pressable>
          ))}
        </View>
        <View style={styles.searchRow}>
          <TextInput
            style={styles.input}
            value={q}
            onChangeText={setQ}
            placeholder={`Search for a ${kind === "movie" ? "movie" : "show"} to request`}
            placeholderTextColor={colors.textFaint}
            returnKeyType="search"
            onSubmitEditing={() => void runSearch()}
            accessibilityLabel="Request search"
          />
          <Pressable onPress={() => void runSearch()} accessibilityLabel="Search" style={styles.searchBtn}>
            <Text style={styles.searchBtnText}>Find</Text>
          </Pressable>
        </View>

        {searching ? <ActivityIndicator color={colors.accent} style={{ marginVertical: spacing.md }} /> : null}
        {results.map((r) => {
          const inLibrary = r.in_library === true;
          const done = inLibrary || requested.has(r.external_id) || r.requested === true;
          const label = inLibrary ? "In library" : done ? "Requested" : "Request";
          return (
            <View key={`${r.kind}-${r.external_id}`} style={styles.resultRow}>
              <View style={styles.meta}>
                <Text style={styles.title} numberOfLines={1}>
                  {r.title} {r.year ? `(${r.year})` : ""}
                </Text>
                <Text style={styles.kindLabel}>{r.kind || kind}</Text>
              </View>
              <Pressable
                disabled={done}
                onPress={() => void request(r)}
                accessibilityRole="button"
                accessibilityLabel={done ? label : `Request ${r.title}`}
                style={[styles.reqBtn, done && styles.reqBtnDone]}
              >
                <Text style={[styles.reqText, done && styles.reqTextDone]}>{label}</Text>
              </Pressable>
            </View>
          );
        })}

        <Text style={styles.section}>My Requests</Text>
        <QueryState
          isLoading={requests.isLoading}
          isError={requests.isError}
          data={requests.data}
          onRetry={requests.refetch}
          isEmpty={(d) => d.length === 0}
          emptyTitle="No requests"
        >
          {(rows) => (
            <View>
              {rows.map((item) => (
                <View key={item.id} style={styles.row}>
                  <View style={styles.meta}>
                    <Text style={styles.title} numberOfLines={1}>
                      {item.title} {item.year ? `(${item.year})` : ""}
                    </Text>
                    <Text style={styles.kindLabel}>{item.kind}</Text>
                  </View>
                  <Text style={[styles.status, { color: STATUS_COLOR[item.stuck ? "stuck" : item.status] ?? colors.textMuted }]}>
                    {item.stuck ? "Stuck" : item.status}
                  </Text>
                </View>
              ))}
            </View>
          )}
        </QueryState>

        {visibleRequestSections(role).includes("admin") ? (
          <View>
            <Text style={styles.section}>Admin queue</Text>
            {admin.isError ? (
              <Pressable onPress={() => void admin.refetch()} accessibilityRole="button">
                <Text style={styles.kindLabel}>Could not load the queue. Retry</Text>
              </Pressable>
            ) : admin.isLoading ? (
              <ActivityIndicator color={colors.accent} />
            ) : adminQueueRows(admin.data ?? []).length === 0 ? (
              <Text style={styles.kindLabel}>Nothing waiting on you.</Text>
            ) : adminQueueRows(admin.data ?? []).map((item) => (
              <View key={item.id} style={styles.row}>
                <View style={styles.meta}>
                  <Text style={styles.title} numberOfLines={1}>{item.title}</Text>
                  <Text style={styles.kindLabel}>
                    {item.kind} · {item.requested_by ?? "unknown"} · {item.stuck ? "Stuck" : "Pending"}
                  </Text>
                </View>
                {canModerateRequest(role, item.status) ? (
                  <View style={styles.actions}>
                    <Pressable disabled={acting === item.id} onPress={() => void action(item, "approve")}
                      accessibilityRole="button" accessibilityLabel={`Approve ${item.title}`} style={styles.reqBtn}>
                      <Text style={styles.reqText}>Approve</Text>
                    </Pressable>
                    <Pressable disabled={acting === item.id} onPress={() => void action(item, "deny")}
                      accessibilityRole="button" accessibilityLabel={`Deny ${item.title}`} style={styles.reqBtn}>
                      <Text style={styles.reqText}>Deny</Text>
                    </Pressable>
                  </View>
                ) : item.stuck ? (
                  <Pressable disabled={acting === item.id} onPress={() => void action(item, "retry")}
                    accessibilityRole="button" accessibilityLabel={`Retry search for ${item.title}`} style={styles.reqBtn}>
                    <Text style={styles.reqText}>Retry search</Text>
                  </Pressable>
                ) : null}
              </View>
            ))}
          </View>
        ) : null}

        <View style={styles.notificationHeader}>
          <Text style={styles.section}>Notifications{notifications.data?.unread ? ` (${notifications.data.unread})` : ""}</Text>
          {notifications.data?.unread ? (
            <Pressable accessibilityRole="button" accessibilityLabel="Mark all notifications read"
              onPress={async () => {
                try {
                  await readNotifications(api);
                  await notifications.refetch();
                } catch { Alert.alert("Couldn't mark notifications read", "Please try again."); }
              }}>
              <Text style={styles.kindLabel}>Mark all read</Text>
            </Pressable>
          ) : null}
        </View>
        {notifications.isError ? (
          <Pressable accessibilityRole="button" onPress={() => void notifications.refetch()}>
            <Text style={styles.kindLabel}>Could not load notifications. Retry</Text>
          </Pressable>
        ) : notifications.data?.items.length === 0 ? (
          <Text style={styles.kindLabel}>No notifications.</Text>
        ) : notifications.data?.items.map((note) => (
          <Pressable key={note.id} accessibilityRole="button"
            accessibilityLabel={`${note.read ? "Read" : "Unread"}: ${note.title}`}
            onPress={async () => {
              if (note.read) return;
              try {
                await readNotifications(api, [note.id]);
                await notifications.refetch();
              } catch { Alert.alert("Couldn't mark notification read", "Please try again."); }
            }} style={styles.row}>
            <View style={styles.meta}>
              <Text style={[styles.title, note.read && styles.readTitle]}>{note.title}</Text>
              {note.body ? <Text style={styles.kindLabel}>{note.body}</Text> : null}
            </View>
            {!note.read ? <Text style={styles.unread}>●</Text> : null}
          </Pressable>
        ))}
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  kindRow: { flexDirection: "row", gap: spacing.sm, marginBottom: spacing.md },
  chip: {
    minHeight: 40,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.line,
    justifyContent: "center",
  },
  chipActive: { backgroundColor: colors.accent, borderColor: colors.accent },
  chipText: { fontFamily: fonts.uiMedium, fontSize: 14, color: colors.text },
  chipTextActive: { color: colors.background, fontFamily: fonts.uiSemiBold },
  searchRow: { flexDirection: "row", gap: spacing.sm, alignItems: "center" },
  input: {
    flex: 1,
    minHeight: MIN_TOUCH,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.line,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
    color: colors.text,
    paddingHorizontal: spacing.md,
    fontFamily: fonts.ui,
    fontSize: 15,
  },
  searchBtn: {
    minHeight: MIN_TOUCH,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.pill,
    backgroundColor: colors.accent,
    alignItems: "center",
    justifyContent: "center",
  },
  searchBtnText: { fontFamily: fonts.uiSemiBold, color: colors.background, fontSize: 15 },
  resultRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingVertical: spacing.sm,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.line,
  },
  reqBtn: {
    minHeight: 40,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.accent,
    justifyContent: "center",
  },
  reqBtnDone: { borderColor: colors.textFaint },
  reqText: { fontFamily: fonts.uiSemiBold, color: colors.accent, fontSize: 14 },
  reqTextDone: { color: colors.textFaint },
  section: { ...typography.label, marginTop: spacing.xl, marginBottom: spacing.sm },
  row: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingVertical: spacing.md,
  },
  meta: { flex: 1 },
  title: { ...typography.body },
  kindLabel: { ...typography.caption, textTransform: "capitalize" },
  status: { ...typography.label, textTransform: "capitalize" },
  actions: { flexDirection: "row", gap: spacing.xs },
  notificationHeader: { flexDirection: "row", alignItems: "baseline", justifyContent: "space-between" },
  readTitle: { color: colors.textMuted },
  unread: { color: colors.accent, fontSize: 16 },
});
