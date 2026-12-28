// node:test: where the room bar's member menu (⋯) opens. The bar sits at the
// bottom of the watch page; the menu must open up and stay inside the viewport
// (at 02210bd it opened down, below the bar, out of reach at 1280x800 and
// 1920x1080). The markup side (opens up before any JS runs) is in
// room-render.test.ts.
//
// Run: node --import ./scripts/register-ts-loader.mjs --test lib/room-menu.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { placeRoomMemberMenu, ROOM_MENU_DEFAULT_PLACEMENT } from "./room-menu.ts";
import type { Rect } from "./menu-position.ts";

const size = { width: 160, height: 96 };

function rectOf(p: { left: number; top: number }): Rect {
  return { left: p.left, top: p.top, right: p.left + size.width, bottom: p.top + size.height };
}
function inside(r: Rect, vp: { width: number; height: number }): boolean {
  return r.left >= 0 && r.top >= 0 && r.right <= vp.width && r.bottom <= vp.height;
}

// The ⋯ button as measured in the click-through: the bar spans 755-800 at
// 1280x800 and 1035-1080 at 1920x1080.
for (const [vp, anchor] of [
  [{ width: 1280, height: 800 }, { left: 380, top: 768, right: 392, bottom: 788 }],
  [{ width: 1920, height: 1080 }, { left: 380, top: 1048, right: 392, bottom: 1068 }],
] as const) {
  test(`bottom room bar at ${vp.width}x${vp.height}: the menu opens up, inside the viewport`, () => {
    const p = placeRoomMemberMenu(anchor, size, vp);
    assert.equal(p.placement, "up");
    const r = rectOf(p);
    assert.ok(r.bottom <= anchor.top, `menu bottom ${r.bottom} overlaps the button top ${anchor.top}`);
    assert.ok(inside(r, vp), `menu ${JSON.stringify(r)} leaves the viewport`);
  });
}

test("the default (before measuring) is up", () => {
  assert.equal(ROOM_MENU_DEFAULT_PLACEMENT, "up");
});

test("no room above: the menu flips down and stays inside", () => {
  const vp = { width: 1280, height: 800 };
  const anchor = { left: 380, top: 12, right: 392, bottom: 32 };
  const p = placeRoomMemberMenu(anchor, size, vp);
  assert.equal(p.placement, "down");
  assert.ok(rectOf(p).top >= anchor.bottom);
  assert.ok(inside(rectOf(p), vp));
});

test("a button near the left edge: the menu is clamped inside horizontally", () => {
  const vp = { width: 360, height: 640 };
  const anchor = { left: 10, top: 600, right: 22, bottom: 620 };
  const p = placeRoomMemberMenu(anchor, size, vp);
  assert.equal(p.placement, "up");
  assert.ok(p.left >= 8);
  assert.ok(inside(rectOf(p), vp));
});

test("a small phone with the bar wrapped near the right edge: still inside", () => {
  const vp = { width: 360, height: 640 };
  const anchor = { left: 340, top: 610, right: 352, bottom: 630 };
  const p = placeRoomMemberMenu(anchor, size, vp);
  assert.ok(inside(rectOf(p), vp));
  assert.ok(rectOf(p).bottom <= anchor.top);
});
