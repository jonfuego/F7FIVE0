import { useRouter } from "expo-router";
import { Eye, EyeOff } from "lucide-react-native";
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { loginMessage } from "@/api/loginMessage";
import { cleartextWarning, isPublicCleartext } from "@/lib/serverUrl";
import { passkeysAvailable, serverHasPasskeys } from "@/auth/passkey";
import { useAuth } from "@/state/auth";
import { getApiBase, IS_TV, normalizeServerUrl, saveServerUrl } from "@/state/config";
import { keyboardAvoidBehavior } from "@/lib/keyboardBehavior";
import { colors, MIN_TOUCH, radius, spacing, typography } from "@/state/theme";
import { loginInitialField } from "@/tv/loginFocus";
import { TV_FORM_MAX_WIDTH, TV_TYPE } from "@/tv/layout";
import { TVNoFocus } from "@/tv/TVFocusZone";
import { TV_CONTROL, TV_OVERSCAN, TV_RING_STYLE } from "@/tv/tvTheme";
import { useTVFocus } from "@/tv/useTVFocus";
import { HiveWordmark } from "@/ui/HiveWordmark";
import { IconButton } from "@/ui/IconButton";
import { TV_FOCUS } from "@/ui/tvFocus";

const messageFor = loginMessage;

/** An explicit http:// address to a public host sends the password across the
 * internet in the clear. Ask first; resolves true only if the person goes ahead.
 * Anything else (https, or http on the local network) needs no question. */
function confirmCleartext(address: string): Promise<boolean> {
  const base = normalizeServerUrl(address);
  if (!isPublicCleartext(base)) return Promise.resolve(true);
  const warning = cleartextWarning(base);
  return new Promise((resolve) => {
    Alert.alert(
      warning.title,
      warning.message,
      [
        { text: "Cancel", style: "cancel", onPress: () => resolve(false) },
        { text: warning.confirm, style: "destructive", onPress: () => resolve(true) },
      ],
      { cancelable: true, onDismiss: () => resolve(false) },
    );
  });
}

export default function LoginScreen(): React.ReactElement {
  const { signIn, signInWithPasskey } = useAuth();
  const router = useRouter();
  const [server, setServer] = useState(getApiBase());
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [passkeyBusy, setPasskeyBusy] = useState(false);
  const [serverPasskeys, setServerPasskeys] = useState(false);
  const usernameRef = useRef<TextInput>(null);
  const passwordRef = useRef<TextInput>(null);
  const [field, setField] = useState<"server" | "username" | "password" | null>(null);
  // TV only. Pressable's own `focused` never turns true on the old architecture, so the two buttons read
  // the remote's focus from the tracker (src/tv); the phone's copies stay false and draw nothing new.
  const passkeyTv = useTVFocus();
  const signInTv = useTVFocus();
  // Where the remote starts: the username when the server is already filled in. Fixed at mount so
  // typing in the server field never pulls focus away.
  const firstField = useRef(loginInitialField(getApiBase())).current;

  // Offer passkey sign-in only when this device can do it and the typed server
  // has passkeys on (https). Re-checked shortly after the address stops changing.
  const deviceCanPasskey = passkeysAvailable();
  useEffect(() => {
    if (!deviceCanPasskey) return;
    let alive = true;
    setServerPasskeys(false);
    const base = normalizeServerUrl(server);
    if (!base) return;
    const t = setTimeout(() => {
      serverHasPasskeys(base).then((on) => {
        if (alive) setServerPasskeys(on);
      });
    }, 500);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [server, deviceCanPasskey]);
  const showPasskey = deviceCanPasskey && serverPasskeys;

  // Leave by our own hand as well as the root gate's: a signed-in session must
  // never sit on this screen. A failed navigation is not a failed sign-in.
  const leaveLogin = useCallback(() => {
    try {
      router.replace("/");
    } catch {
      /* the root gate navigates on the status change */
    }
  }, [router]);

  const onPasskey = useCallback(async () => {
    if (busy || passkeyBusy) return;
    setError(null);
    setPasskeyBusy(true);
    try {
      if (!(await confirmCleartext(server))) return;
      setServer(await saveServerUrl(server));
      await signInWithPasskey();
      leaveLogin();
    } catch (e) {
      // Fall back to the password form on a cancelled or failed passkey.
      const msg = e instanceof Error ? e.message : "unknown";
      setError(
        msg === "invalid_credentials"
          ? "That passkey isn't registered on this server. Use your password."
          : msg === "unreachable" || msg === "too_many_attempts"
            ? messageFor(e)
            : "Passkey sign-in was cancelled or unavailable. Use your password.",
      );
    } finally {
      setPasskeyBusy(false);
    }
  }, [busy, passkeyBusy, leaveLogin, server, signInWithPasskey]);

  const submit = useCallback(async () => {
    if (busy) return;
    setError(null);
    if (!server.trim()) {
      setError("Enter your F7FIVE0 server address.");
      return;
    }
    if (!username.trim() || !password) {
      setError("Enter your username and password.");
      return;
    }
    setBusy(true);
    try {
      // Before the address is saved or a password leaves the phone.
      if (!(await confirmCleartext(server))) {
        setError("Not signed in. Use an https:// address, or confirm to use http.");
        return;
      }
      setServer(await saveServerUrl(server));
      await signIn(username.trim().toLowerCase(), password);
      leaveLogin();
    } catch (e) {
      setError(messageFor(e));
    } finally {
      setBusy(false);
    }
  }, [busy, server, username, password, signIn, leaveLogin]);

  return (
    <SafeAreaView style={styles.safe}>
      <KeyboardAvoidingView behavior={keyboardAvoidBehavior(Platform.OS)} style={styles.flex}>
        <ScrollView
          contentContainerStyle={styles.center}
          keyboardShouldPersistTaps="handled"
          keyboardDismissMode="on-drag"
          showsVerticalScrollIndicator={false}
        >
          <View style={styles.logo}>
            {IS_TV ? (
              // The wordmark's tap handler would be a focus stop with no highlight.
              <TVNoFocus>
                <HiveWordmark height={TV_CONTROL.logoLarge} />
              </TVNoFocus>
            ) : (
              <HiveWordmark height={40} />
            )}
          </View>

          <TextInput
            style={[styles.input, field === "server" && styles.fieldFocused]}
            onFocus={() => setField("server")}
            onBlur={() => setField((f) => (f === "server" ? null : f))}
            hasTVPreferredFocus={IS_TV && firstField === "server"}
            placeholder="Server, e.g. 192.168.1.20:3001"
            placeholderTextColor={colors.textFaint}
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="url"
            value={server}
            onChangeText={setServer}
            returnKeyType="next"
            onSubmitEditing={() => usernameRef.current?.focus()}
            accessibilityLabel="Server"
          />

          {showPasskey ? (
            <>
              <Pressable
                ref={passkeyTv.ref}
                onFocus={passkeyTv.onFocus}
                onBlur={passkeyTv.onBlur}
                onPress={onPasskey}
                disabled={passkeyBusy || busy}
                accessibilityRole="button"
                accessibilityLabel="Sign in with passkey"
                style={({ pressed, focused }) => [
                  styles.passkeyButton,
                  pressed && styles.passkeyButtonPressed,
                  (focused || passkeyTv.focused) && styles.focusRing,
                  (passkeyBusy || busy) && styles.buttonBusy,
                ]}
              >
                {passkeyBusy ? (
                  <ActivityIndicator color={colors.accent} />
                ) : (
                  <Text style={styles.passkeyButtonText}>Sign in with passkey</Text>
                )}
              </Pressable>

              <View style={styles.dividerRow}>
                <View style={styles.dividerLine} />
                <Text style={styles.dividerText}>or use your password</Text>
                <View style={styles.dividerLine} />
              </View>
            </>
          ) : null}

          <TextInput
            ref={usernameRef}
            style={[styles.input, field === "username" && styles.fieldFocused]}
            onFocus={() => setField("username")}
            onBlur={() => setField((f) => (f === "username" ? null : f))}
            hasTVPreferredFocus={IS_TV && firstField === "username"}
            placeholder="Username"
            placeholderTextColor={colors.textFaint}
            autoCapitalize="none"
            autoCorrect={false}
            value={username}
            onChangeText={setUsername}
            returnKeyType="next"
            onSubmitEditing={() => passwordRef.current?.focus()}
            accessibilityLabel="Username"
          />

          <View style={[styles.passwordRow, field === "password" && styles.fieldFocused]}>
            <TextInput
              ref={passwordRef}
              style={styles.passwordInput}
              onFocus={() => setField("password")}
              onBlur={() => setField((f) => (f === "password" ? null : f))}
              placeholder="Password"
              placeholderTextColor={colors.textFaint}
              secureTextEntry={!showPassword}
              value={password}
              onChangeText={setPassword}
              returnKeyType="go"
              onSubmitEditing={submit}
              accessibilityLabel="Password"
            />
            <IconButton
              icon={showPassword ? EyeOff : Eye}
              onPress={() => setShowPassword((v) => !v)}
              accessibilityLabel={showPassword ? "Hide password" : "Show password"}
              color={colors.textMuted}
            />
          </View>

          {error ? (
            <Text style={styles.error} accessibilityLiveRegion="polite">
              {error}
            </Text>
          ) : null}

          <Pressable
            ref={signInTv.ref}
            onFocus={signInTv.onFocus}
            onBlur={signInTv.onBlur}
            onPress={submit}
            disabled={busy || passkeyBusy}
            accessibilityRole="button"
            accessibilityLabel="Sign in"
            style={({ pressed, focused }) => [
              styles.button,
              pressed && styles.buttonPressed,
              (focused || signInTv.focused) && styles.focusRing,
              busy && styles.buttonBusy,
            ]}
          >
            {busy ? (
              <ActivityIndicator color={colors.onHive} />
            ) : (
              <Text style={styles.buttonText}>Sign in</Text>
            )}
          </Pressable>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  flex: { flex: 1 },
  center: {
    flexGrow: 1,
    justifyContent: "center",
    padding: spacing.xl,
    gap: spacing.md,
    // TV: a centred form column inside the overscan margins, not a phone layout stretched to 1440 dp.
    ...(IS_TV ? { alignSelf: "center" as const, width: "100%" as const, maxWidth: TV_FORM_MAX_WIDTH, paddingHorizontal: TV_OVERSCAN.h, paddingVertical: TV_OVERSCAN.v, gap: spacing.md } : {}),
  },
  logo: { alignItems: "center", marginBottom: spacing.sm },
  input: {
    minHeight: IS_TV ? TV_CONTROL.field : MIN_TOUCH + 6,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
    paddingHorizontal: spacing.lg,
    color: colors.text,
    fontSize: IS_TV ? TV_TYPE.button : 16,
  },
  passwordRow: {
    flexDirection: "row",
    alignItems: "center",
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
    paddingRight: spacing.xs,
  },
  passwordInput: {
    flex: 1,
    minHeight: IS_TV ? TV_CONTROL.field : MIN_TOUCH + 6,
    paddingHorizontal: spacing.lg,
    color: colors.text,
    fontSize: IS_TV ? TV_TYPE.button : 16,
  },
  error: { ...typography.body, color: colors.danger, textAlign: "center", ...(IS_TV ? { fontSize: TV_TYPE.body } : {}) },
  // Visible ring while the D-pad (or a keyboard) has the button; touch never sets `focused`.
  focusRing: {
    borderWidth: IS_TV ? TV_RING_STYLE.width : TV_FOCUS.ringWidth,
    borderColor: TV_FOCUS.ringColor,
    transform: [{ scale: IS_TV ? TV_RING_STYLE.scale : TV_FOCUS.scale }],
  },
  // The field the cursor is in: a TextInput has no `focused` style state, and on a TV the remote's
  // focus would otherwise be invisible on the three fields.
  fieldFocused: { borderWidth: 2, borderColor: TV_FOCUS.ringColor },
  button: {
    minHeight: IS_TV ? TV_CONTROL.field : MIN_TOUCH + 4,
    backgroundColor: colors.accent,
    borderRadius: radius.pill,
    alignItems: "center",
    justifyContent: "center",
    marginTop: spacing.sm,
  },
  buttonPressed: { backgroundColor: colors.accentPressed },
  buttonBusy: { opacity: 0.8 },
  // White on hive red (design system on-hive); the old dark label was unreadable.
  buttonText: { color: colors.onHive, fontWeight: "700", fontSize: IS_TV ? TV_TYPE.button : 16 },
  passkeyButton: {
    minHeight: IS_TV ? TV_CONTROL.field : MIN_TOUCH + 4,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.accent,
    alignItems: "center",
    justifyContent: "center",
  },
  passkeyButtonPressed: { backgroundColor: colors.surface },
  passkeyButtonText: { color: colors.accent, fontWeight: "700", fontSize: IS_TV ? TV_TYPE.button : 16 },
  dividerRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  dividerLine: { flex: 1, height: StyleSheet.hairlineWidth, backgroundColor: colors.border },
  dividerText: { ...typography.caption, color: colors.textFaint, ...(IS_TV ? { fontSize: TV_TYPE.caption } : {}) },
});
