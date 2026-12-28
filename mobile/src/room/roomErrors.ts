// Short labels for the room errors a person can hit (spec 11). The server's `detail` code comes in
// the ApiError body (FastAPI `{detail}`); the mirror of the web's errorLabel in room-store.ts.
export function errorDetail(err: unknown): string | null {
  const body = (err as { body?: unknown } | null)?.body;
  const detail = (body as { detail?: unknown } | null | undefined)?.detail;
  return typeof detail === "string" ? detail : null;
}

export function errorLabel(err: unknown): string {
  switch (errorDetail(err)) {
    case "room_full":
      return "Room is full";
    case "already_in_room":
    case "room_open":
      return "Already in a room";
    case "media_not_found":
    case "kind_not_supported":
    case "room_not_found":
      return "Cannot watch this title";
    case "not_ready":
      return "This title is not ready";
    case "room_ended":
      return "Room ended";
    case "no_control":
    case "host_only":
      return "You cannot do that";
    case "feature_disabled":
      return "Watch together is off";
    default:
      if ((err as { status?: unknown } | null)?.status === 429) return "Too many tries, wait a moment";
      return "Something went wrong";
  }
}
