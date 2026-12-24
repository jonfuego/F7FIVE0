/** Phone request screen gates. TV swaps out the entire screen with a .tv.tsx
 * variant; on phones only admins see moderation actions and the queue. */
export function visibleRequestSections(role: string | undefined): ("mine" | "admin")[] {
  return role === "admin" ? ["mine", "admin"] : ["mine"];
}

export function canModerateRequest(role: string | undefined, status: string): boolean {
  return role === "admin" && status === "pending";
}

export function adminQueueRows<T extends { status: string; stuck?: boolean }>(rows: T[]): T[] {
  return rows.filter((r) => r.status === "pending" || (r.status === "approved" && r.stuck === true));
}

export function requestBadge(unread: number | undefined): string {
  if (!unread || unread < 1) return "";
  return unread > 99 ? "99+" : String(unread);
}

export function requestFailureMessage(detail: string | undefined, status?: number): string {
  if (status === 422 && detail?.includes("not configured")) {
    return "Set the quality profile and root folder in Admin > *arr.";
  }
  if (detail === "not_in_arr") return "This title is no longer in Radarr or Sonarr.";
  if (status === 502) return "Radarr or Sonarr could not complete the action. Try again after checking the connection.";
  return "The request did not go through. Please try again.";
}
