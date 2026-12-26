// The app's Watch Together client: the live channel (SSE) plus the rooms HTTP API, both on the signed-in
// ApiClient. Spec Range C and section 9, amendment A1.
//
//   - `clientId` is random per app run (memory only) and sent on every (re)connect of `/api/live`
//     and in every sync report, so the server can tell this device's stream from the user's others.
//   - The stream uses the ApiClient's current access token. `hub.bye token_expired` and a 401 on the
//     stream refresh through the ApiClient's single-flight refresh before reconnecting; `session_ended`,
//     `user_inactive` and `replaced` end the channel; `overflow` and network errors back off (no
//     refresh). The rules live in LiveChannel (src/live/liveChannel.ts) so they have one test home.
//   - `send` is the command route (`POST /api/rooms/{id}/commands`).
import { ApiError } from "@/api/client";
import { LiveChannel, type ByeAction, type LiveEvent, type LiveStatus, type LiveTransport } from "@/live/liveChannel";
import { createRoomsApi, newCmdId, type CommandType, type Http, type RoomSnapshot, type SyncReport } from "./rooms";

/** What the room client needs from ApiClient (src/api/client.ts). */
export interface RoomApiClient {
  request(path: string, init?: RequestInit): Promise<Response>;
  baseUrlValue(): string;
  accessTokenValue(): string | null;
  refreshNow(): Promise<string>;
}

async function readJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let body: unknown;
    try {
      body = await res.json();
    } catch {
      body = undefined;
    }
    throw new ApiError(res.status, `request_failed_${res.status}`, body);
  }
  // Decline, leave, end, a message delete and a reaction answer 204 with no body.
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

/** The rooms API on the ApiClient (auth and the 401 refresh are ApiClient's). */
export function httpFromApi(api: Pick<RoomApiClient, "request">): Http {
  const send = async <T>(method: string, path: string, body?: unknown): Promise<T> =>
    readJson<T>(
      await api.request(path, {
        method,
        headers: body === undefined ? undefined : { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      }),
    );
  return {
    get: <T>(path: string) => send<T>("GET", path),
    post: <T>(path: string, body?: unknown) => send<T>("POST", path, body),
    patch: <T>(path: string, body?: unknown) => send<T>("PATCH", path, body),
    del: <T>(path: string) => send<T>("DELETE", path),
  };
}

export type RoomClientDeps = {
  api: RoomApiClient;
  onEvent?: (event: LiveEvent) => void;
  onStatus?: (status: LiveStatus) => void;
  onBye?: (reason: string, action: ByeAction) => void;
  /** Tests inject these; the app uses the defaults. */
  clientId?: string;
  transport?: LiveTransport;
  baseBackoffMs?: number;
  maxBackoffMs?: number;
  heartbeatTimeoutMs?: number;
  setTimeoutImpl?: typeof setTimeout;
  clearTimeoutImpl?: typeof clearTimeout;
};

export type RoomClient = ReturnType<typeof createRoomClient>;

export function createRoomClient(deps: RoomClientDeps) {
  const clientId = deps.clientId ?? newCmdId();
  const rooms = createRoomsApi(httpFromApi(deps.api));
  const channel = new LiveChannel({
    baseUrl: () => deps.api.baseUrlValue(),
    getToken: () => deps.api.accessTokenValue(),
    clientId,
    refresh: () => deps.api.refreshNow(),
    onEvent: deps.onEvent,
    onStatus: deps.onStatus,
    onBye: deps.onBye,
    transport: deps.transport,
    baseBackoffMs: deps.baseBackoffMs,
    maxBackoffMs: deps.maxBackoffMs,
    heartbeatTimeoutMs: deps.heartbeatTimeoutMs,
    setTimeoutImpl: deps.setTimeoutImpl,
    clearTimeoutImpl: deps.clearTimeoutImpl,
  });
  return {
    clientId,
    rooms,
    connect: () => channel.connect(),
    close: () => channel.close(),
    status: () => channel.getStatus(),
    /** A room command (play, pause, seek, next). The reply is the new snapshot. */
    send(roomId: string, type: CommandType, posMs?: number): Promise<RoomSnapshot> {
      return rooms.command(roomId, type, posMs);
    },
    /** This device's sync report (`client_id` filled in here). */
    report(roomId: string, r: Omit<SyncReport, "client_id">): Promise<void> {
      return rooms.sync(roomId, { ...r, client_id: clientId });
    },
  };
}
