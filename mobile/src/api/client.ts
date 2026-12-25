/** Typed API client with single-flight refresh.
 *
 * Rules (spec M4):
 *  - The access token is kept in memory only; the refresh token lives only in
 *    the injected TokenStore (SecureStore in the app).
 *  - Concurrent 401s trigger exactly ONE refresh (single-flight); all waiters
 *    share the same in-flight refresh promise.
 *  - A refresh never undoes a sign-in or sign-out that happened while it was
 *    in flight: it works on the session it started with (see `epoch`).
 *  - Network errors never clear the session (they throw NetworkError).
 *  - Only a definitive 401 from the refresh call (or a missing refresh
 *    token) signs the user out (clears the store, calls onLogout, throws
 *    AuthError). A 5xx, a timeout or a dropped connection is retried twice
 *    (0.5 s, 1.5 s) and then throws NetworkError with the session kept. The
 *    decision lives in ./refreshOutcome.
 *
 * Everything is dependency-injected (fetch, tokenStore, onLogout) so the whole
 * module unit-tests in Node with no native modules.
 */
import { decideRefresh, retryDelayMs, type RefreshOutcome } from "./refreshOutcome";
import { LoginThrottledError, parseRetryAfter } from "./throttle";
import type { TokenStore } from "./tokenStore";

export class NetworkError extends Error {
  constructor(message = "network_error", readonly cause?: unknown) {
    super(message);
    this.name = "NetworkError";
  }
}

export class AuthError extends Error {
  constructor(message = "auth_error") {
    super(message);
    this.name = "AuthError";
  }
}

export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly body?: unknown) {
    super(message);
    this.name = "ApiError";
  }
}

export interface ClientMeta {
  device_name?: string;
  platform?: string;
  client_version?: string;
}

export interface ApiClientDeps {
  /** A fixed origin, or a getter so the server can change at runtime. */
  baseUrl: string | (() => string);
  tokenStore: TokenStore;
  fetchImpl?: typeof fetch;
  onLogout?: () => void;
  clientMeta?: ClientMeta;
  /** Backoff wait between refresh retries. Tests inject an instant one. */
  sleepImpl?: (ms: number) => Promise<void>;
}

/** A refresh call that never answers must not hang every request behind it. */
const REFRESH_TIMEOUT_MS = 10_000;

interface TokenPair {
  access_token: string;
  refresh_token: string;
}

export class ApiClient {
  private accessToken: string | null = null;
  private refreshPromise: Promise<string> | null = null;
  /** Counts sign-ins and sign-outs. A refresh remembers it at the start; if it
   * changed, the person signed in (or out) while the refresh was waiting, and
   * the refresh must not clear that session, call onLogout or overwrite its
   * tokens with an older chain's. */
  private epoch = 0;
  private readonly baseUrlSource: string | (() => string);
  private readonly store: TokenStore;
  private readonly fetchImpl: typeof fetch;
  private readonly onLogout?: () => void;
  private readonly meta: ClientMeta;
  private readonly sleep: (ms: number) => Promise<void>;

  constructor(deps: ApiClientDeps) {
    this.baseUrlSource = deps.baseUrl;
    this.store = deps.tokenStore;
    this.fetchImpl = deps.fetchImpl ?? fetch;
    this.onLogout = deps.onLogout;
    this.meta = deps.clientMeta ?? {};
    this.sleep = deps.sleepImpl ?? ((ms) => new Promise((r) => setTimeout(r, ms)));
  }

  private get baseUrl(): string {
    const v = typeof this.baseUrlSource === "function" ? this.baseUrlSource() : this.baseUrlSource;
    return v.replace(/\/+$/, "");
  }

  hasSession(): boolean {
    return this.accessToken !== null;
  }

  /** Public auth header for authenticated media loads (e.g. <Image> headers on
   * /api/art/*). Empty when signed out. */
  authHeaders(): Record<string, string> {
    return this.authHeader();
  }

  baseUrlValue(): string {
    return this.baseUrl;
  }

  /** The current access token (memory only), for the live stream's Bearer header. */
  accessTokenValue(): string | null {
    return this.accessToken;
  }

  /** Refresh the access token now, through the same single-flight path a 401 takes
   * (the live channel calls it after `hub.bye token_expired` or a 401 on the stream). */
  refreshNow(): Promise<string> {
    return this.refreshAccess();
  }

  /** Adopt a refresh token already in the store (app launch): try one refresh
   * so we start with a valid access token. A network failure here is not a
   * logout; it just means we start offline and retry lazily. */
  async bootstrap(): Promise<boolean> {
    const refresh = await this.readRefresh();
    if (!refresh) return false;
    try {
      await this.refreshAccess();
      return true;
    } catch (e) {
      if (e instanceof AuthError) return false;
      // NetworkError: keep the (still-valid) refresh token; caller can retry.
      throw e;
    }
  }

  async login(username: string, password: string): Promise<void> {
    let res: Response;
    try {
      res = await this.fetchImpl(`${this.baseUrl}/api/auth/login`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          username,
          password,
          client_type: "native",
          device_name: this.meta.device_name,
          platform: this.meta.platform,
          client_version: this.meta.client_version,
        }),
      });
    } catch (e) {
      throw new NetworkError("login_network_error", e);
    }
    if (res.status === 401) {
      throw new ApiError(401, "invalid_credentials");
    }
    if (res.status === 429) {
      // Locked out: the server says how long. The login screen shows it.
      throw new LoginThrottledError(parseRetryAfter(res.headers?.get("retry-after")));
    }
    if (!res.ok) {
      throw new ApiError(res.status, `login_failed_${res.status}`);
    }
    const body = (await res.json()) as TokenPair;
    this.epoch += 1;
    this.accessToken = body.access_token;
    await this.inStore(() => this.store.setRefresh(body.refresh_token));
  }

  /** Adopt an already-issued token pair (e.g. from a passkey login performed
   * outside this client, which needs a native module the client stays free of).
   * Same effect as login(): access token in memory, refresh token in the store. */
  async adoptSession(pair: { access_token: string; refresh_token: string }): Promise<void> {
    this.epoch += 1;
    this.accessToken = pair.access_token;
    await this.inStore(() => this.store.setRefresh(pair.refresh_token));
  }

  async logout(): Promise<void> {
    this.epoch += 1;
    const epoch = this.epoch;
    const refresh = await this.readRefresh();
    if (refresh) {
      try {
        await this.fetchImpl(`${this.baseUrl}/api/auth/logout`, {
          method: "POST",
          headers: {
            "content-type": "application/json",
            ...this.authHeader(),
          },
          body: JSON.stringify({ refresh_token: refresh }),
        });
      } catch {
        // Best effort; local clear happens regardless.
      }
    }
    await this.clearSession(epoch);
  }

  private authHeader(): Record<string, string> {
    return this.accessToken ? { authorization: `Bearer ${this.accessToken}` } : {};
  }

  private async clearSession(epoch?: number): Promise<boolean> {
    if (epoch !== undefined && this.epoch !== epoch) return false;
    this.accessToken = null;
    // In order with every other store write, and only if that session is still the current one when
    // it runs: a sign-in that queued its token behind this clear keeps it.
    await this.inStore(async () => {
      if (epoch === undefined || this.epoch === epoch) await this.store.clear();
    });
    return epoch === undefined || this.epoch === epoch;
  }

  /** Writes and clears of the refresh token go through one queue, so a slow secure-store write (a
   * sign-in's token) can never be overtaken by an older clear. Reads wait for the writes already queued,
   * so a refresh that starts while a sign-in is saving its token reads that token, not nothing. */
  private storeQueue: Promise<void> = Promise.resolve();
  private inStore<T>(op: () => Promise<T>): Promise<T> {
    const run = this.storeQueue.then(op, op);
    this.storeQueue = run.then(
      () => undefined,
      () => undefined,
    );
    return run;
  }
  private readRefresh(): Promise<string | null> {
    return this.storeQueue.then(() => this.store.getRefresh());
  }

  /** Single-flight refresh. All concurrent callers await the same promise. */
  private refreshAccess(): Promise<string> {
    if (!this.refreshPromise) {
      this.refreshPromise = this.doRefresh().finally(() => {
        this.refreshPromise = null;
      });
    }
    return this.refreshPromise;
  }

  private async doRefresh(): Promise<string> {
    const epoch = this.epoch;
    let res: Response | null = null;
    for (let retriesUsed = 0; ; retriesUsed += 1) {
      // Read the token on every attempt: whoever stored a newer one (a 409
      // retry after another caller rotated it, a sign-in) wins.
      const refresh = await this.readRefresh();
      if (this.epoch !== epoch) return this.supersededRefresh();
      if (!refresh) {
        // No refresh token at all -> definitive: send to login. Unless a sign-in or sign-out came in
        // while the token was being cleared, in which case that session is left alone.
        if (!(await this.clearSession(epoch))) return this.supersededRefresh();
        this.onLogout?.();
        throw new AuthError("no_refresh_token");
      }
      const { outcome, response } = await this.refreshOnce(refresh);
      if (this.epoch !== epoch) return this.supersededRefresh();
      const decision = decideRefresh(outcome, retriesUsed);
      if (decision === "refreshed") {
        res = response;
        break;
      }
      if (decision === "retry") {
        await this.sleep(retryDelayMs(retriesUsed));
        continue;
      }
      if (decision === "sign-out") {
        // Definitive: the API rejected the refresh token. Sign out (of this session only).
        if (!(await this.clearSession(epoch))) return this.supersededRefresh();
        this.onLogout?.();
        throw new AuthError("refresh_rejected");
      }
      // keep-session: restart, 5xx, timeout, dropped connection (retries used
      // up) or an unexpected non-401 answer. DO NOT clear anything; the caller
      // fails this request and the next one tries again.
      throw new NetworkError(
        outcome.kind === "response" ? `refresh_failed_${outcome.status}` : `refresh_${outcome.kind}`,
      );
    }
    const body = (await res!.json()) as TokenPair;
    if (this.epoch !== epoch) return this.supersededRefresh();
    this.accessToken = body.access_token;
    await this.inStore(async () => {
      // Queued behind a sign-in's own write: an older chain's token never replaces a newer one.
      if (this.epoch === epoch) await this.store.setRefresh(body.refresh_token);
    });
    if (this.epoch !== epoch) return this.supersededRefresh();
    return this.accessToken;
  }

  /** A sign-in or sign-out happened while this refresh was running. Leave that
   * session alone: after a sign-in the caller retries with the new access
   * token; after a sign-out there is nothing to retry with. */
  private supersededRefresh(): string {
    if (this.accessToken) return this.accessToken;
    throw new AuthError("session_changed");
  }

  /** One refresh call, reduced to an outcome the pure helper can judge. */
  private async refreshOnce(
    refresh: string,
  ): Promise<{ outcome: RefreshOutcome; response: Response | null }> {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), REFRESH_TIMEOUT_MS);
    try {
      const response = await this.fetchImpl(`${this.baseUrl}/api/auth/refresh`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ refresh_token: refresh }),
        signal: ctl.signal,
      });
      return { outcome: { kind: "response", status: response.status }, response };
    } catch {
      return {
        outcome: ctl.signal.aborted ? { kind: "timeout" } : { kind: "network-error" },
        response: null,
      };
    } finally {
      clearTimeout(timer);
    }
  }

  /** Authenticated fetch. On a 401 it refreshes once (single-flight) and
   * retries the request exactly once. */
  async request(path: string, init: RequestInit = {}): Promise<Response> {
    const url = path.startsWith("http") ? path : `${this.baseUrl}${path}`;
    const sentEpoch = this.epoch;
    let res: Response;
    try {
      res = await this.fetchImpl(url, this.withAuth(init));
    } catch (e) {
      throw new NetworkError("request_network_error", e);
    }
    if (res.status !== 401) return res;

    // A sign-in or sign-out happened while this request was away: its 401 belongs to the old session
    // (or to no session at all), so it must not start a refresh that could clear the new one. After a
    // sign-in retry once with the new token; after a sign-out there is nothing to retry with.
    if (this.epoch !== sentEpoch) {
      if (!this.accessToken) throw new AuthError("session_changed");
    } else {
      // 401 -> refresh (shared) then retry once.
      await this.refreshAccess();
    }
    try {
      return await this.fetchImpl(url, this.withAuth(init));
    } catch (e) {
      throw new NetworkError("retry_network_error", e);
    }
  }

  /** JSON convenience wrapper. Throws ApiError on non-2xx. */
  async json<T>(path: string, init: RequestInit = {}): Promise<T> {
    const res = await this.request(path, init);
    if (!res.ok) {
      let body: unknown;
      try {
        body = await res.json();
      } catch {
        body = undefined;
      }
      throw new ApiError(res.status, `request_failed_${res.status}`, body);
    }
    return (await res.json()) as T;
  }

  private withAuth(init: RequestInit): RequestInit {
    return {
      ...init,
      headers: {
        ...(init.headers ?? {}),
        ...this.authHeader(),
      },
    };
  }
}

export function createApiClient(deps: ApiClientDeps): ApiClient {
  return new ApiClient(deps);
}
