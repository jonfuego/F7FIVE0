// The two ways a request that left before a sign-in could still sign the new session out, with a secure
// store that is slow to write (Android's keystore can take a few hundred ms).
import { ApiClient } from "../client";

function json(status: number, body: unknown = {}): Response {
  return { status, ok: status >= 200 && status < 300, headers: { get: () => null }, json: async () => body } as unknown as Response;
}
const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

function slowStore(writeMs: number, clearMs = 0) {
  const s = {
    value: null as string | null,
    clearCount: 0,
    async getRefresh() {
      return s.value;
    },
    async setRefresh(t: string) {
      await wait(writeMs);
      s.value = t;
    },
    async clear() {
      await wait(clearMs);
      s.clearCount += 1;
      s.value = null;
    },
  };
  return s;
}

describe("a request sent while signed out, answered while the sign-in is being saved", () => {
  it("does not clear the token that is being written, and is retried with the new session", async () => {
    const store = slowStore(40);
    let loggedOut = 0;
    const fetchImpl = jest.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/api/auth/login")) return json(200, { access_token: "access-login", refresh_token: "refresh-login" });
      const auth = new Headers(init?.headers).get("authorization");
      if (!auth) {
        await wait(10); // the 401 arrives after the sign-in has begun saving its token
        return json(401);
      }
      return json(auth === "Bearer access-login" ? 200 : 401);
    }) as unknown as typeof fetch;
    const client = new ApiClient({ baseUrl: "http://x", tokenStore: store, fetchImpl, sleepImpl: async () => {}, onLogout: () => (loggedOut += 1) });

    const early = client.request("/api/progress"); // no token yet
    await client.login("jon", "pw");
    const res = await early;

    expect(res.status).toBe(200);
    expect(loggedOut).toBe(0);
    expect(store.clearCount).toBe(0);
    expect(store.value).toBe("refresh-login");
    expect(client.hasSession()).toBe(true);
  });

  it("a clear that was started before the sign-in cannot land on top of its token", async () => {
    // A refresh found no token while signed out and is clearing the (already empty) store slowly.
    const store = slowStore(0, 40);
    let loggedOut = 0;
    const fetchImpl = jest.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/api/auth/login")) return json(200, { access_token: "access-login", refresh_token: "refresh-login" });
      const auth = new Headers(init?.headers).get("authorization");
      return json(auth === "Bearer access-login" ? 200 : 401);
    }) as unknown as typeof fetch;
    const client = new ApiClient({ baseUrl: "http://x", tokenStore: store, fetchImpl, sleepImpl: async () => {}, onLogout: () => (loggedOut += 1) });

    const early = client.request("/api/progress").catch(() => null); // 401 -> refresh -> no token -> slow clear
    await wait(5);
    await client.login("jon", "pw"); // signs in while that clear is still running
    await early;
    await wait(80);

    expect(store.value).toBe("refresh-login");
    expect(loggedOut).toBe(0);
    expect(client.hasSession()).toBe(true);
  });
});
