// Where the remote starts on the sign-in screen. The server address is usually already filled in (the
// APK stamp, or the address used last time), so the useful first stop is the username; with an empty
// address it is the server field. Pure, so jest covers it.
export type LoginField = "server" | "username";

export function loginInitialField(serverText: string): LoginField {
  return serverText.trim().length > 0 ? "username" : "server";
}
