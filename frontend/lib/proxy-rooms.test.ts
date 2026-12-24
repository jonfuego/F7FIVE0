// node:test: proxy.ts routes /api/rooms and /api/rooms/* to the Next BFF for a
// browser (cookie only) and straight to the API for a Bearer client, exactly like
// /api/requests. Without the prefix the browser's room calls would reach the API
// with a cookie and no Bearer (a 401): this is the BFF smoke for that, at the
// proxy function level.
//
// Run: node --import ./scripts/register-ts-loader.mjs --test lib/proxy-rooms.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { NextRequest } from "next/server";
import { proxy } from "../proxy.ts";

const rewritten = (res: Response) => res.headers.get("x-middleware-rewrite");

function call(path: string, headers: Record<string, string> = {}, method = "GET") {
  return proxy(new NextRequest(`http://localhost:3001${path}`, { method, headers: { host: "localhost:3001", ...headers } }));
}

const COOKIE = { cookie: "mh_refresh=abc; mh_access=def" };

test("browser (cookie only): /api/rooms and /api/rooms/* stay with the Next BFF", () => {
  for (const path of ["/api/rooms", "/api/rooms/people?media_file_id=m", "/api/rooms/abc/join", "/api/rooms/abc/commands"]) {
    const res = call(path, COOKIE, path.endsWith("join") || path.endsWith("commands") || path === "/api/rooms" ? "POST" : "GET");
    assert.equal(rewritten(res), null, `${path} must not be rewritten to the API`);
    assert.equal(res.status, 200, path);
  }
});

test("a Bearer client or a signed query goes straight to the API", () => {
  assert.match(rewritten(call("/api/rooms/abc", { ...COOKIE, authorization: "Bearer tok" })) ?? "", /127\.0\.0\.1:8001\/api\/rooms\/abc/);
  assert.match(rewritten(call("/api/rooms?sig=1", COOKIE)) ?? "", /8001\/api\/rooms/);
});

test("the live stream and requests keep their BFF routing (unchanged)", () => {
  assert.equal(rewritten(call("/api/live", COOKIE)), null);
  assert.equal(rewritten(call("/api/requests", COOKIE)), null);
  assert.match(rewritten(call("/api/something-else", COOKIE)) ?? "", /8001\/api\/something-else/);
});

test("no session: an API path is refused with a redirect to login, not forwarded", () => {
  const res = call("/api/rooms/abc/join", {}, "POST");
  assert.equal(rewritten(res), null);
  assert.equal(res.status, 307);
  assert.match(res.headers.get("location") ?? "", /\/login$/);
});

test("a cross-origin cookie POST to /api/rooms is refused before it reaches the route", () => {
  const res = call("/api/rooms", { ...COOKIE, origin: "https://evil.example" }, "POST");
  assert.equal(res.status, 403);
});

test("the cloudflared sample routes ^/api/rooms/.* and ^/api/live$ to Next above the broad API rule", () => {
  const yml = readFileSync(new URL("../../cloudflared/config.yml", import.meta.url), "utf8");
  const at = (needle: string) => yml.indexOf(needle);
  const broad = at("path: ^/api/.*");
  assert.ok(at("path: ^/api/rooms/.*") > 0 && at("path: ^/api/rooms/.*") < broad);
  assert.ok(at("path: ^/api/live$") > 0 && at("path: ^/api/live$") < broad);
});
