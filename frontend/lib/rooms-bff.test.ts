// node:test: the BFF side of /api/rooms and /api/live (Range B acceptance 8,
// Sentinel S1 body cap, Sentinel S8 fixed live upstream).
//
// Run: node --import ./scripts/register-ts-loader.mjs --test lib/rooms-bff.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { BODY_LIMIT, readCappedBody } from "./body-cap.ts";
import { forwardRooms, type RoomsUpstream } from "./rooms-bff.ts";
import { liveUpstreamUrl, openLiveUpstream } from "./live-bff.ts";

function chunkedRequest(chunks: Uint8Array[], init: { method?: string; headers?: Record<string, string> } = {}) {
  let sent = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (sent < chunks.length) controller.enqueue(chunks[sent++]);
      else controller.close();
    },
  });
  // `duplex: "half"` is required to send a stream body; no Content-Length is set.
  return new Request("http://localhost/api/rooms/abc/commands", {
    method: init.method ?? "POST",
    headers: init.headers,
    body,
    duplex: "half",
  } as RequestInit & { duplex: "half" });
}

const kb = (n: number) => new Uint8Array(1024 * n).fill(120);

function recorder(status = 200, payload = "{}") {
  const calls: { path: string; method: string; body: unknown }[] = [];
  const upstream: RoomsUpstream = async (path, init) => {
    calls.push({ path, method: init.method, body: init.body });
    return new Response(status === 204 ? null : payload, { status, headers: { "content-type": "application/json" } });
  };
  return { calls, upstream };
}

// ---- body cap on the stream (acceptance 8) ----------------------------------------------

test("a chunked body with no Content-Length is cut at 4 KB: 413, never forwarded", async () => {
  const { calls, upstream } = recorder();
  const req = chunkedRequest([kb(1), kb(1), kb(1), kb(1), kb(1)]);
  assert.equal(req.headers.get("content-length"), null);
  const res = await forwardRooms(req, ["abc", "commands"], "POST", upstream);
  assert.equal(res.status, 413);
  assert.deepEqual(await res.json(), { detail: "body_too_large" });
  assert.equal(calls.length, 0);
});

test("the reader stops pulling at the cap instead of draining the stream", async () => {
  let pulled = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      pulled += 1;
      controller.enqueue(kb(1));
      if (pulled > 1000) controller.close();
    },
  });
  const out = await readCappedBody({ headers: new Headers(), body }, BODY_LIMIT);
  assert.deepEqual(out, { ok: false, reason: "too_large" });
  assert.ok(pulled < 20, `pulled ${pulled} chunks`);
});

test("a declared length over the limit is refused before reading; a small lie is still counted", async () => {
  const { calls, upstream } = recorder();
  const declared = chunkedRequest([new TextEncoder().encode("{}")], { headers: { "content-length": "9000" } });
  assert.equal((await forwardRooms(declared, ["abc", "sync"], "POST", upstream)).status, 413);
  const lying = chunkedRequest([kb(3), kb(3)], { headers: { "content-length": "10" } });
  assert.equal((await forwardRooms(lying, ["abc", "sync"], "POST", upstream)).status, 413);
  assert.equal(calls.length, 0);
});

test("a body of exactly 4 KB passes, a small JSON body is forwarded parsed", async () => {
  const r = recorder();
  const exact = new TextEncoder().encode(JSON.stringify({ pad: "x".repeat(BODY_LIMIT - 10) }).padEnd(BODY_LIMIT, " "));
  assert.equal(exact.byteLength, BODY_LIMIT);
  assert.equal((await forwardRooms(chunkedRequest([exact]), ["abc", "sync"], "POST", r.upstream)).status, 200);
  const small = chunkedRequest([new TextEncoder().encode('{"cmd_id":"1","type":"pause"}')]);
  await forwardRooms(small, ["abc", "commands"], "POST", r.upstream);
  assert.deepEqual(r.calls.at(-1), { path: "/api/rooms/abc/commands", method: "POST", body: { cmd_id: "1", type: "pause" } });
});

test("invalid JSON is 400 and is not forwarded", async () => {
  const { calls, upstream } = recorder();
  const res = await forwardRooms(chunkedRequest([new TextEncoder().encode("{nope")]), ["abc", "join"], "POST", upstream);
  assert.equal(res.status, 400);
  assert.deepEqual(await res.json(), { detail: "invalid_json" });
  assert.equal(calls.length, 0);
});

// ---- fixed upstream path and query -------------------------------------------------------

test("the upstream path is rebuilt from validated segments only", async () => {
  const { calls, upstream } = recorder();
  const get = (url: string) => new Request(url, { method: "GET" });
  for (const bad of [["..", "admin"], ["abc", "..%2f..%2fadmin"], ["a b"], ["abc/def"], ["x".repeat(65)]]) {
    const res = await forwardRooms(get("http://localhost/api/rooms/x"), bad, "GET", upstream);
    assert.equal(res.status, 404, JSON.stringify(bad));
  }
  assert.equal(calls.length, 0);
  await forwardRooms(get("http://localhost/api/rooms/people?media_file_id=M&evil=1&limit=5"), ["people"], "GET", upstream);
  assert.equal(calls[0].path, "/api/rooms/people?media_file_id=M&limit=5");
});

test("a query string is never forwarded on a non-GET", async () => {
  const { calls, upstream } = recorder();
  const req = new Request("http://localhost/api/rooms?x=1", { method: "POST", body: "{}" });
  await forwardRooms(req, [], "POST", upstream);
  assert.equal(calls[0].path, "/api/rooms");
});

test("204 passes through without a body; other statuses mirror the API", async () => {
  const r204 = recorder(204, "");
  const res = await forwardRooms(new Request("http://localhost/api/rooms/abc/leave", { method: "POST" }), ["abc", "leave"], "POST", r204.upstream);
  assert.equal(res.status, 204);
  const r404 = recorder(404, '{"detail":"room_not_found"}');
  const nf = await forwardRooms(new Request("http://localhost/api/rooms/abc", { method: "GET" }), ["abc"], "GET", r404.upstream);
  assert.equal(nf.status, 404);
  assert.deepEqual(await nf.json(), { detail: "room_not_found" });
});

test("the route files export only the methods the API has, and use the shared helper", () => {
  const catchAll = readFileSync(new URL("../app/api/rooms/[...path]/route.ts", import.meta.url), "utf8");
  const root = readFileSync(new URL("../app/api/rooms/route.ts", import.meta.url), "utf8");
  assert.deepEqual([...catchAll.matchAll(/export async function (\w+)/g)].map((m) => m[1]).sort(), ["DELETE", "GET", "PATCH", "POST"]);
  assert.deepEqual([...root.matchAll(/export async function (\w+)/g)].map((m) => m[1]), ["POST"]);
  for (const src of [catchAll, root]) {
    assert.match(src, /forwardRooms\(/);
    assert.equal(/\.text\(\)|\.json\(\)/.test(src), false, "no unbounded body read in a route file");
  }
});

// ---- S8: /api/live forwards a fixed URL and only a UUID client_id --------------------------

const API = "http://127.0.0.1:8001";
const UUID = "3f2b8c1e-5a4d-4e0b-9a77-0c1d2e3f4a5b";

test("S8: the upstream URL is fixed; only a UUID client_id is forwarded", () => {
  assert.deepEqual(liveUpstreamUrl(API, "http://localhost:3001/api/live"), { ok: true, url: `${API}/api/live` });
  assert.deepEqual(liveUpstreamUrl(API, `http://localhost:3001/api/live?client_id=${UUID.toUpperCase()}`), {
    ok: true,
    url: `${API}/api/live?client_id=${UUID}`,
  });
  // nothing else of the query string survives
  assert.deepEqual(liveUpstreamUrl(API, `http://localhost/api/live?x=1&client_id=${UUID}&token=abc&%2e%2e=1`), {
    ok: true,
    url: `${API}/api/live?client_id=${UUID}`,
  });
  assert.deepEqual(liveUpstreamUrl(API, "http://localhost/api/live?foo=bar&redirect=http://evil.example"), {
    ok: true,
    url: `${API}/api/live`,
  });
});

test("S8: a client_id that is not a UUID, or repeated, is refused and nothing is forwarded", async () => {
  for (const bad of ["abc", "", `${UUID}%26admin%3D1`, `${UUID}/../x`, "00000000-0000-0000-0000-00000000000g"]) {
    const t = liveUpstreamUrl(API, `http://localhost/api/live?client_id=${bad}`);
    assert.equal(t.ok, false, bad);
  }
  assert.equal(liveUpstreamUrl(API, `http://localhost/api/live?client_id=${UUID}&client_id=${UUID}`).ok, false);
  let fetched = 0;
  const res = await openLiveUpstream({
    apiOrigin: API,
    requestUrl: "http://localhost/api/live?client_id=nope",
    access: "tok",
    signal: new AbortController().signal,
    fetchImpl: (async () => {
      fetched += 1;
      return new Response("");
    }) as typeof fetch,
  });
  assert.equal(res.status, 422);
  assert.deepEqual(await res.json(), { detail: "invalid_client_id" });
  assert.equal(fetched, 0);
});

test("S8: openLiveUpstream fetches exactly the fixed URL with the Bearer and manual redirects", async () => {
  const seen: { url: string; init: RequestInit }[] = [];
  await openLiveUpstream({
    apiOrigin: API,
    requestUrl: `http://localhost/api/live?client_id=${UUID}&evil=1`,
    access: "tok",
    signal: new AbortController().signal,
    fetchImpl: (async (url: string, init: RequestInit) => {
      seen.push({ url, init });
      return new Response("");
    }) as unknown as typeof fetch,
  });
  assert.equal(seen[0].url, `${API}/api/live?client_id=${UUID}`);
  assert.equal(new Headers(seen[0].init.headers).get("authorization"), "Bearer tok");
  assert.equal(seen[0].init.redirect, "manual");
});

test("S8: the live route uses the helper and never reads the raw query itself", () => {
  const src = readFileSync(new URL("../app/api/live/route.ts", import.meta.url), "utf8");
  assert.match(src, /openLiveUpstream\(/);
  assert.equal(/nextUrl\.search|\.search\b|searchParams/.test(src.replace(/\/\/.*$/gm, "")), false);
});
