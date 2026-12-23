/** Pure view rules for the request page. A pending title needs moderation; an
 * approved title only comes back to the queue if it has been stuck >3 days. */
export function requestQueueRows<T extends { status: string; stuck?: boolean }>(rows: T[]): T[] {
  return rows.filter((row) => row.status === "pending" || (row.status === "approved" && row.stuck === true));
}

export function requestStatusLabel(row: { status: string; stuck?: boolean }): string {
  return row.stuck ? "Stuck" : row.status;
}

export function notificationBadge(unread: number | undefined): string {
  if (!unread || unread < 1) return "";
  return unread > 99 ? "99+" : String(unread);
}
