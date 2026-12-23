import assert from "node:assert/strict";
import test from "node:test";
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
