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

/** A request body from the browser: empty is "no body", valid JSON is the value, anything
 * else is `ok: false` so the route answers 400 instead of throwing a 500. */
export type ParsedBody = { ok: true; body: unknown } | { ok: false };

export function parseJsonBody(text: string): ParsedBody {
  if (text.length === 0) return { ok: true, body: undefined };
  try {
    return { ok: true, body: JSON.parse(text) };
  } catch {
    return { ok: false };
  }
}
