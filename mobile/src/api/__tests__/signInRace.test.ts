// Sign out, then sign in, with the app's background requests still firing (progress sync, queue sync,
// query retries). Real ApiClient, a model server that rotates and revokes like the real one, and random
// latencies on the network and on the secure store. After the sign-in resolves, the person must end up
// signed in with the token kept: no late "logged out" event may land on top of the new session.
import { ApiClient } from "../client";
import type { TokenStore } from "../tokenStore";

function rng(seed: number): () => number {
  let s = seed >>> 0;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

interface Sim {
  client: ApiClient;
  /** The model server and token store, so a second client can be started the way a reopened app starts. */
  server: typeof fetch;
  tokenStore: TokenStore;
  events: string[];
  store: { value: string | null };
  stop: () => Promise<void>;
  signIn: () => Promise<void>;
  signOut: () => Promise<void>;
  statusAfterSignIn: () => string;
}

function build(seed: number): Sim {
  const rand = rng(seed);
  const lat = (max: number) => sleep(Math.floor(rand() * max));
  // Model server.
  let n = 0;
  const sessions = new Map<string, { live: boolean; refresh: string; used: Set<string> }>();
  const accessToSession = new Map<string, string>();
  const refreshToSession = new Map<string, string>();
  const issue = (sid: string) => {
    n += 1;
    const s = sessions.get(sid)!;
    const refresh = `r${n}`;
    const access = `a${n}`;
    s.used.add(s.refresh);
    s.refresh = refresh;
    refreshToSession.set(refresh, sid);
    accessToSession.set(access, sid);
    return { access_token: access, refresh_token: refresh };
  };
  const json = (status: number, body: unknown = {}) =>
    ({ status, ok: status >= 200 && status < 300, headers: { get: () => null }, json: async () => body }) as unknown as Response;
  const server = async (url: string, init?: RequestInit): Promise<Response> => {
    await lat(6);
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    const auth = (init?.headers as Record<string, string> | undefined)?.authorization;
    let res: Response;
    if (url.endsWith("/api/auth/login")) {
      n += 1;
      const sid = `s${n}`;
      sessions.set(sid, { live: true, refresh: "", used: new Set() });
      res = json(200, issue(sid));
    } else if (url.endsWith("/api/auth/refresh")) {
      const sid = refreshToSession.get(body.refresh_token);
      const s = sid ? sessions.get(sid) : undefined;
      if (!s || !s.live) res = json(401);
      else if (s.refresh !== body.refresh_token) {
        s.live = false; // reuse of a rotated token kills the session
        res = json(401);
      } else res = json(200, issue(sid!));
    } else if (url.endsWith("/api/auth/logout")) {
      const sid = refreshToSession.get(body.refresh_token);
      if (sid) sessions.get(sid)!.live = false;
      res = json(200);
    } else {
      const tok = auth?.replace("Bearer ", "");
      const sid = tok ? accessToSession.get(tok) : undefined;
      res = sid && sessions.get(sid)!.live ? json(200, { ok: true }) : json(401);
    }
    await lat(6);
    return res;
  };
  // Secure store with latency.
  const store = {
    value: null as string | null,
  };
  const tokenStore: TokenStore = {
    async getRefresh() {
      await lat(8);
      return store.value;
    },
    async setRefresh(t: string) {
      await lat(8);
      store.value = t;
    },
    async clear() {
      await lat(8);
      store.value = null;
    },
  };
  const events: string[] = [];
  const client = new ApiClient({
    baseUrl: "http://x",
    tokenStore,
    fetchImpl: server as unknown as typeof fetch,
    sleepImpl: async () => {},
    onLogout: () => events.push("onLogout"),
  });
  let running = true;
  const pollers: Promise<void>[] = [];
  for (let i = 0; i < 3; i += 1) {
    pollers.push(
      (async () => {
        while (running) {
          await sleep(1 + Math.floor(rand() * 6));
          try {
            await client.request("/api/progress");
          } catch {
            /* a signed-out request failing is normal */
          }
        }
      })(),
    );
  }
  let afterSignIn = "";
  return {
    client,
    server: server as unknown as typeof fetch,
    tokenStore,
    events,
    store,
    stop: async () => {
      running = false;
      await Promise.all(pollers);
    },
    signIn: async () => {
      await client.login("u", "p");
      events.push("signedIn");
    },
    signOut: async () => {
      await client.logout();
      events.push("signedOut");
    },
    statusAfterSignIn: () => afterSignIn || (afterSignIn = events[events.length - 1] ?? ""),
  };
}

describe("signing in again after a sign-out, with background requests running", () => {
  it("never ends signed out with a valid session on disk", async () => {
    const failures: string[] = [];
    for (let seed = 1; seed <= 60; seed += 1) {
      const sim = build(seed);
      await sim.signIn(); // the first session
      const rand = rng(seed * 7919);
      await sleep(Math.floor(rand() * 20));
      await sim.signOut();
      await sleep(Math.floor(rand() * 25)); // typing the password
      await sim.signIn();
      await sleep(60); // everything in flight settles
      await sim.stop();
      const last = sim.events[sim.events.length - 1];
      if (last !== "signedIn" || sim.store.value === null) {
        failures.push(`seed ${seed}: events=${sim.events.join(",")} store=${sim.store.value}`);
      }
      // Closing and reopening the app: a new client reads only what is on disk. The saved token must still
      // be one the server accepts, or the person is signed in on screen but logged out the next time.
      const reopened = new ApiClient({
        baseUrl: "http://x",
        tokenStore: sim.tokenStore,
        fetchImpl: sim.server,
        sleepImpl: async () => {},
      });
      const restored = await reopened.bootstrap().catch(() => false);
      if (!restored) failures.push(`seed ${seed}: reopening the app would sign out; events=${sim.events.join(",")}`);
    }
    expect(failures).toEqual([]);
  }, 120000);
});
