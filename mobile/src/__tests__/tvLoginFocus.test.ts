// D-pad focus on the sign-in screen (tester release item 6). On a TV the remote moves focus
// between the three fields and the buttons; a button with no focus style is invisible to the
// person holding the remote. Reads the source, so it fails when a button loses its ring.
import { readFileSync } from "fs";
import { join } from "path";

const login = readFileSync(join(__dirname, "..", "..", "app", "login.tsx"), "utf8").replace(/\s+/g, " ");

describe("sign-in screen on a TV", () => {
  it("draws a focus ring on the Sign in button and the passkey button", () => {
    // The style callback of each button reads `focused` (Pressable's own, which a phone keyboard sets) or
    // the remote's tracked focus (src/tv), and applies the shared TV ring. Pressable's own `focused`
    // never turns true on the TV build (old architecture), which is why the tracked state was added.
    const callbacks = login.match(/style=\{\(\{ pressed, focused \}\) => \[ styles\.(button|passkeyButton),/g) ?? [];
    expect(callbacks).toHaveLength(2);
    expect(login.match(/\(focused \|\| (signInTv|passkeyTv)\.focused\) && styles\.focusRing/g) ?? []).toHaveLength(2);
    expect(login).toContain("focusRing: { borderWidth: IS_TV ? TV_RING_STYLE.width : TV_FOCUS.ringWidth, borderColor: TV_FOCUS.ringColor, transform: [{ scale: IS_TV ? TV_RING_STYLE.scale : TV_FOCUS.scale }], }");
  });

  it("draws a focus ring on the three fields, which have no `focused` style state of their own", () => {
    expect(login).toContain('style={[styles.input, field === "server" && styles.fieldFocused]}');
    expect(login).toContain('style={[styles.input, field === "username" && styles.fieldFocused]}');
    expect(login).toContain('<View style={[styles.passwordRow, field === "password" && styles.fieldFocused]}>');
    expect(login.match(/onFocus=\{\(\) => setField\(/g) ?? []).toHaveLength(3);
    expect(login.match(/onBlur=\{\(\) => setField\(/g) ?? []).toHaveLength(3);
  });

  it("keeps the field order the remote walks: server, username, password, then the buttons", () => {
    const at = (needle: string) => login.indexOf(needle);
    expect(at('accessibilityLabel="Server"')).toBeGreaterThan(-1);
    expect(at('accessibilityLabel="Server"')).toBeLessThan(at("ref={usernameRef}"));
    expect(at("ref={usernameRef}")).toBeLessThan(at("ref={passwordRef}"));
    expect(at("ref={passwordRef}")).toBeLessThan(at('accessibilityLabel="Sign in"'));
  });
});
