import { useEffect } from "react";

import { authRedirect, type AuthRouteStatus } from "./authRoute";

/** How long to wait before asking the router again, and how many times. */
export const REDIRECT_RETRY_MS = 500;
export const REDIRECT_RETRIES = 6;

/** Keeps the app on the screen the sign-in state wants: /login while signed out, off it once signed in.
 * A `replace` issued while the navigator is mid-transition (just after a sign-out, or as the login
 * screen closes) can be dropped, which left a signed-in person sitting on the login screen until the
 * app was reopened. So the redirect is repeated until the segments move, then stops. */
export function useAuthRedirect(
  status: AuthRouteStatus,
  segments: readonly string[],
  replace: (target: "/login" | "/") => void,
): void {
  useEffect(() => {
    const target = authRedirect(status, segments);
    if (!target) return;
    replace(target);
    let tries = 0;
    const timer = setInterval(() => {
      tries += 1;
      if (tries > REDIRECT_RETRIES) {
        clearInterval(timer);
        return;
      }
      replace(target);
    }, REDIRECT_RETRY_MS);
    return () => clearInterval(timer);
    // segments is a fresh array per navigation state; the joined key is what matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, segments.join("/"), replace]);
}
