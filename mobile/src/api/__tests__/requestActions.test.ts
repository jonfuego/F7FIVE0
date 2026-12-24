import { ApiClient, ApiError } from "../client";
import { approveRequest, denyRequest, retryRequestSearch, readNotifications } from "../media";
import type { TokenStore } from "../tokenStore";

jest.mock("@/state/config", () => ({ getApiBase: () => "http://x" }));
const store: TokenStore = {
  async getRefresh() { return "refresh"; },
  async setRefresh() {},
  async clear() {},
};
function reply(status: number, body: unknown): Response {
  return { status, ok: status >= 200 && status < 300, async json() { return body; } } as Response;
}
function answering(status: number, body: unknown) {
  const fetchImpl = jest.fn(async () => reply(status, body));
  const api = new ApiClient({ baseUrl: "http://x", tokenStore: store, fetchImpl: fetchImpl as unknown as typeof fetch });
  return { api, fetchImpl };
}

it.each([
  ["approve", approveRequest, "/api/requests/r1/approve", undefined],
  ["deny", (api: ApiClient, id: string) => denyRequest(api, id, "Not now"), "/api/requests/r1/deny", { note: "Not now" }],
  ["retry", retryRequestSearch, "/api/requests/r1/retry-search", undefined],
])("%s posts the admin request action and returns the row", async (_, action, url, body) => {
  const { api, fetchImpl } = answering(200, { id: "r1", status: "approved" });
  await expect(action(api, "r1")).resolves.toMatchObject({ id: "r1" });
  const [path, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
  expect(path).toBe(`http://x${url}`);
  expect(init.method).toBe("POST");
  if (body) expect(JSON.parse(init.body as string)).toEqual(body);
});

it("the phone never shows a successful action after the server rejects it", async () => {
  const { api } = answering(502, { detail: "arr_add_failed" });
  await expect(approveRequest(api, "r1")).rejects.toBeInstanceOf(ApiError);
});

it("marking the in-app notifications read sends their ids, or all", async () => {
  const { api, fetchImpl } = answering(200, { unread: 0, items: [] });
  await readNotifications(api, ["n1"]);
  await readNotifications(api);
  const [url1, init1] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
  const [url2, init2] = fetchImpl.mock.calls[1] as unknown as [string, RequestInit];
  expect(url1).toBe("http://x/api/requests/notifications/read");
  expect(init1.method).toBe("POST");
  expect(JSON.parse(init1.body as string)).toEqual({ ids: ["n1"] });
  expect(url2).toBe(url1);
  expect(JSON.parse(init2.body as string)).toEqual({});
});
