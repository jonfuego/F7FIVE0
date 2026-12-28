// hub.bye and 401 handling (spec 9, amendment A1, Range C acceptance 5) through the app's room client
// (roomClient.ts: LiveChannel on the ApiClient), with a fake SSE transport, manual timers and an
// injected expired token that the refresh replaces.
import { byeAction, type LiveTransport } from "@/live/liveChannel";
import { createRoomClient, type RoomApiClient } from "@/room/roomClient";

type Handlers = { onOpen: () => void; onFrame: (d: string) => void; onClose: (i: { status: number }) => void };

function harness() {
  const opens: { url: string; token: string | null }[] = [];
  let h: Handlers | null = null;
  const transport: LiveTransport = {
    open(args) {
      h = args;
      opens.push({ url: args.url, token: args.token });
      return { close: () => undefined };
    },
  };
  type Timer = { fn: () => void; ms: number; id: number };
  let timers: Timer[] = [];
  let nextId = 1;
  const setTimeoutImpl = ((fn: () => void, ms: number) => {
    const t = { fn, ms, id: nextId++ };
    timers.push(t);
    return t.id;
  }) as unknown as typeof setTimeout;
  const clearTimeoutImpl = ((id: number) => {
    timers = timers.filter((t) => t.id !== id);
  }) as unknown as typeof clearTimeout;
  let token = "expired-token";
  let refreshes = 0;
  const api: RoomApiClient = {
    request: async () => new Response("{}"),
    baseUrlValue: () => "http://srv",
    accessTokenValue: () => token,
    refreshNow: async () => {
      refreshes += 1;
      token = `fresh-${refreshes}`;
      return token;
    },
  };
  const byes: string[] = [];
  const client = createRoomClient({
    api,
    transport,
    clientId: "cid-1",
    setTimeoutImpl,
    clearTimeoutImpl,
    baseBackoffMs: 1000,
    heartbeatTimeoutMs: 45_000,
    onBye: (r, a) => byes.push(`${r}:${a}`),
  });
  const flush = () => new Promise((r) => setImmediate(r));
  /** Pending reconnect timers (the heartbeat timer is 45 s). */
  const reconnects = () => timers.filter((t) => t.ms !== 45_000);
  async function fire(): Promise<void> {
    const t = reconnects()[0];
    timers = timers.filter((x) => x !== t);
    t.fn();
    await flush();
    await flush();
  }
  return {
    client,
    opens,
    byes,
    reconnects,
    fire,
    refreshes: () => refreshes,
    open: () => h?.onOpen(),
    frame: (type: string, data: unknown) => h?.onFrame(JSON.stringify({ type, data })),
    close: (status: number) => h?.onClose({ status }),
  };
}

describe("byeAction table", () => {
  it("matches spec 9 and A1", () => {
    expect(byeAction("token_expired")).toBe("refresh_reconnect_now");
    expect(byeAction("session_ended")).toBe("stop");
    expect(byeAction("user_inactive")).toBe("stop");
    expect(byeAction("replaced")).toBe("stop");
    expect(byeAction("overflow")).toBe("reconnect_backoff");
    expect(byeAction("something_new")).toBe("reconnect_backoff");
  });
});

describe("the room client's live channel", () => {
  it("sends client_id and the current token", () => {
    const t = harness();
    t.client.connect();
    expect(t.opens[0]).toEqual({ url: "http://srv/api/live?client_id=cid-1", token: "expired-token" });
  });

  it("token_expired: refreshes, then reconnects at once (no backoff) with the new token", async () => {
    const t = harness();
    t.client.connect();
    t.open();
    t.frame("hub.bye", { reason: "token_expired" });
    expect(t.byes).toEqual(["token_expired:refresh_reconnect_now"]);
    expect(t.reconnects().map((x) => x.ms)).toEqual([0]);
    await t.fire();
    expect(t.refreshes()).toBe(1);
    expect(t.opens).toHaveLength(2);
    expect(t.opens[1].token).toBe("fresh-1");
    expect(t.opens[1].url).toContain("client_id=cid-1");
  });

  it.each(["session_ended", "user_inactive", "replaced"])("%s: no reconnect", (reason) => {
    const t = harness();
    t.client.connect();
    t.open();
    t.frame("hub.bye", { reason });
    expect(t.reconnects()).toEqual([]);
    t.close(0); // the server closes the stream after the bye
    expect(t.reconnects()).toEqual([]);
    expect(t.opens).toHaveLength(1);
    expect(t.refreshes()).toBe(0);
    expect(t.client.status()).toBe("closed");
  });

  it("overflow: reconnects with backoff and no refresh", async () => {
    const t = harness();
    t.client.connect();
    t.open();
    t.frame("hub.bye", { reason: "overflow" });
    t.close(0);
    expect(t.reconnects().map((x) => x.ms)).toEqual([1000]);
    await t.fire();
    expect(t.refreshes()).toBe(0);
    expect(t.opens).toHaveLength(2);
  });

  it("a 401 on the stream refreshes once, then reconnects (backoff kept, no loop)", async () => {
    const t = harness();
    t.client.connect();
    t.close(401);
    expect(t.reconnects()).toHaveLength(1);
    await t.fire();
    expect(t.refreshes()).toBe(1);
    expect(t.opens[1].token).toBe("fresh-1");
    t.close(401);
    expect(t.reconnects()[0].ms).toBeGreaterThan(1000);
  });

  it("a network drop backs off without a refresh", async () => {
    const t = harness();
    t.client.connect();
    t.close(0);
    await t.fire();
    expect(t.refreshes()).toBe(0);
    expect(t.opens).toHaveLength(2);
  });
});
