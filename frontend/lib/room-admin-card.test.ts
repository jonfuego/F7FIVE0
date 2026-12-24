// Q5 (Jon, 2026-12-23, spec v2.1 amendments): there is no retention setting. The Admin
// Rooms card shows every room (an ended room stays until an admin deletes it) and only
// the two settings the API still has.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { RoomsCard, type AdminRoom } from "../components/admin/RoomsCard.tsx";

const noop = () => {};

const ended: AdminRoom = {
  id: "r1",
  host: { id: "h", display_name: "Host" },
  title: "Old film",
  media_kind: "movie",
  state: "ended",
  ended_reason: "host_ended",
  members: 0,
  created_at: "2020-01-01T00:00:00Z",
  ended_at: "2020-01-01T02:00:00Z",
};

test("the admin Rooms card has the Enabled switch and Max members and nothing about retention", () => {
  const html = renderToStaticMarkup(
    h(RoomsCard, { rooms: [], settings: { enabled: true, max_members: 6 }, onSettings: noop, onEnd: noop }),
  );
  assert.equal((html.match(/type="number"/g) ?? []).length, 1, "one number input: Max members");
  assert.equal((html.match(/type="checkbox"/g) ?? []).length, 1, "one checkbox: Enabled");
  assert.match(html, /Max members/);
  assert.doesNotMatch(html, /retention/i);
});

test("an ended room of any age is listed, with no End button", () => {
  const html = renderToStaticMarkup(
    h(RoomsCard, { rooms: [ended], settings: { enabled: true, max_members: 6 }, onSettings: noop, onEnd: noop }),
  );
  assert.match(html, /Old film/);
  assert.match(html, /Ended · host_ended/);
  assert.doesNotMatch(html, /End room/);
});

test("the card source no longer names a retention window or a retention setting", () => {
  const src = readFileSync(fileURLToPath(new URL("../components/admin/RoomsCard.tsx", import.meta.url)), "utf8");
  assert.doesNotMatch(src, /retention/i);
});
