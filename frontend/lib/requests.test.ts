import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import * as requests from "./requests.ts";
import { requestQueueRows, requestStatusLabel, notificationBadge } from "./requests.ts";

test("queue contains pending and stuck approved; not ordinary approved or completed", () => {
  const rows = [
    { status: "pending", stuck: false },
    { status: "approved", stuck: true },
    { status: "approved", stuck: false },
    { status: "available", stuck: false },
    { status: "denied", stuck: false },
  ] as const;
  assert.deepEqual(requestQueueRows([...rows]), [rows[0], rows[1]]);
});

test("stuck is visible in both the queue and requester's list; unread is a badge", () => {
  assert.equal(requestStatusLabel({ status: "approved", stuck: true }), "Stuck");
  assert.equal(requestStatusLabel({ status: "approved", stuck: false }), "approved");
  assert.equal(notificationBadge(0), "");
  assert.equal(notificationBadge(101), "99+");
  assert.equal(notificationBadge(2), "2");
});

test("a bad JSON body is reported, not thrown (the routes answer 400, never 500)", () => {
  const parse = (requests as { parseJsonBody?: (t: string) => unknown }).parseJsonBody;
  assert.equal(typeof parse, "function");
  assert.deepEqual(parse!("{not json"), { ok: false });
  assert.deepEqual(parse!("{\"a\":"), { ok: false });
  assert.deepEqual(parse!("{\"a\":1}"), { ok: true, body: { a: 1 } });
  assert.deepEqual(parse!(""), { ok: true, body: undefined });
});

test("both requests BFF routes parse through parseJsonBody and answer 400 on a bad body", () => {
  for (const file of ["../app/api/requests/route.ts", "../app/api/requests/[...path]/route.ts"]) {
    const src = readFileSync(new URL(file, import.meta.url), "utf8");
    assert.ok(!src.includes("JSON.parse"), `${file} must not call JSON.parse itself`);
    assert.ok(src.includes("parseJsonBody("), `${file} must use parseJsonBody`);
    assert.match(src, /invalid_json[\s\S]{0,40}status: 400/, `${file} must answer 400`);
  }
});
