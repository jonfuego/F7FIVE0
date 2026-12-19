/** Where the signed-in state wants the app to be, as a pure function so jest
 * can cover it. `segments` is expo-router's useSegments() for the current
 * screen. Returns the route to replace to, or null to stay put. */
export type AuthRouteStatus = "loading" | "signedOut" | "signedIn";

export function authRedirect(
  status: AuthRouteStatus,
  segments: readonly string[],
): "/login" | "/" | null {
  if (status === "loading") return null;
  const onLogin = segments[0] === "login";
  if (status === "signedOut" && !onLogin) return "/login";
  if (status === "signedIn" && onLogin) return "/";
  return null;
}
