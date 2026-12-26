// node:test: the music room's components rendered to strings (the spec 10.3 payloads in every
// title), the Media Session rules, and the wiring that has no DOM test of its own.
//
// Run: node --import ./scripts/register-ts-loader.mjs --test lib/room-music-render.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { RoomQueuePanel, formatDuration } from "../components/RoomQueuePanel.tsx";
import { RoomBar } from "../components/RoomBar.tsx";
import { syncMediaSession, type MediaSessionLike } from "./room-media-session.ts";
import { canOfferWatchTogether } from "./room-view.ts";
import type { QueueItem, RoomSnapshot } from "./rooms.ts";

const PAYLOADS = ["<img src=x onerror=alert(1)>", "<script>alert(1)</script>", "javascript:alert(1)", "\"'><svg onload=1>"];
const FORBIDDEN = ["<img src=x", "<script>alert", "<svg onload", "href=", "<a "];
const esc = (t: string) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
const noop = () => {};
const q = (id: string, title: string, current = false): QueueItem => ({ id, media_file_id: `f${id}`, title, duration_ms: 185_000, added_by: null, current });

for (const p of PAYLOADS) {
  test(`queue panel: ${p.slice(0, 14)} as a title renders as text`, () => {
    const html = renderToStaticMarkup(
      h(RoomQueuePanel, { queue: [q("1", p, true), q("2", `${p}\u202e\u200b`)], editable: false, actions: { remove: noop, move: noop } }),
    );
    for (const bad of FORBIDDEN) assert.equal(html.includes(bad), false, bad);
    assert.equal((html.match(new RegExp(esc(p).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "g")) ?? []).length, 2);
    assert.equal(html.includes("\u202e"), false);
    assert.equal(html.includes("\u200b"), false);
  });
}

test("queue panel: a controller gets Move up, Move down and Remove per row, everyone else nothing to press", () => {
  const queue = [q("1", "A", true), q("2", "B"), q("3", "C")];
  const edit = renderToStaticMarkup(h(RoomQueuePanel, { queue, editable: true, actions: { remove: noop, move: noop } }));
  assert.equal((edit.match(/aria-label="Remove"/g) ?? []).length, 3);
  assert.equal((edit.match(/aria-label="Move up"/g) ?? []).length, 1);         // C only: B is first upcoming
  assert.equal((edit.match(/aria-label="Move down"/g) ?? []).length, 1);       // B only
  assert.ok(edit.includes('aria-current="true"') && edit.includes("3:05"));
  const view = renderToStaticMarkup(h(RoomQueuePanel, { queue, editable: false, actions: { remove: noop, move: noop } }));
  assert.equal(/<button/.test(view), false);
  assert.ok(renderToStaticMarkup(h(RoomQueuePanel, { queue: [], editable: true, actions: { remove: noop, move: noop } })).includes("Queue is empty"));
  assert.equal(formatDuration(59_400), "0:59");
});

test("queue panel: a hidden item reads Hidden song with no duration, whatever the row carries", () => {
  const queue: QueueItem[] = [
    q("1", "Now", true),
    { id: "2", media_file_id: null, title: "Leaked Artist - Leaked Title", duration_ms: 123_000, added_by: null, current: false, hidden: true },
    q("3", "After"),
  ];
  const html = renderToStaticMarkup(h(RoomQueuePanel, { queue, editable: false, actions: { remove: noop, move: noop } }));
  assert.equal((html.match(/Hidden song/g) ?? []).length, 1);
  assert.equal(html.includes("Leaked"), false, "a client never shows the title a server sent for a hidden row");
  assert.equal(html.includes("2:03"), false, "nor its duration");
  assert.equal((html.match(/3:05/g) ?? []).length, 2, "the visible rows keep theirs");
  const edit = renderToStaticMarkup(h(RoomQueuePanel, { queue, editable: true, actions: { remove: noop, move: noop } }));
  assert.equal((edit.match(/aria-label="Remove"/g) ?? []).length, 3, "a controller can still remove it");
});

function trackSnap(hasControl: boolean): RoomSnapshot {
  return {
    room: { id: "r1", host_user_id: "u1", media_file_id: "fa", media_kind: "track", title: "Band - Song", state: "open", everyone_controls: false, max_members: 6 },
    state: { room_id: "r1", rev: 1, playing: true, anchor_pos_ms: 0, anchor_server_ms: 0, media_file_id: "fa", hold: null, cmd: null, by_user_id: null, server_ms: 0 },
    members: [],
    me: { user_id: "u1", is_host: hasControl, has_control: hasControl },
  };
}

test("room bar: Next shows for a controller in a music room and not for anyone else", () => {
  const actions = { leave: noop, end: noop, setControl: noop, setEveryone: noop, makeHost: noop, remove: noop, next: noop };
  assert.ok(renderToStaticMarkup(h(RoomBar, { snapshot: trackSnap(true), actions })).includes(">Next<"));
  assert.equal(renderToStaticMarkup(h(RoomBar, { snapshot: trackSnap(false), actions })).includes(">Next<"), false);
});

test("entry points: Watch together is offered for music, still not for podcasts", () => {
  assert.equal(canOfferWatchTogether(true, "track"), true);
  assert.equal(canOfferWatchTogether(true, "podcast_episode"), false);
  assert.equal(canOfferWatchTogether(false, "track"), false);
});

// ---- Media Session -----------------------------------------------------------------------------------------
function fakeSession() {
  const handlers = new Map<string, (() => void) | null>();
  const ms: MediaSessionLike = { metadata: undefined, playbackState: "", setActionHandler: (a, fn) => void handlers.set(a, fn) };
  return { ms, handlers };
}
const info = (over: Partial<Parameters<typeof syncMediaSession>[2]> = {}) => ({ title: "Band - Song", playing: true, canControl: true, play: noop, pause: noop, next: noop, ...over });

test("media session: a controller gets play, pause and next as room commands; others get metadata only", () => {
  const c = fakeSession();
  syncMediaSession(c.ms, (t) => ({ title: t }), info());
  assert.deepEqual(c.ms.metadata, { title: "Band - Song" });
  assert.equal(c.ms.playbackState, "playing");
  assert.deepEqual(["play", "pause", "nexttrack"].map((a) => typeof c.handlers.get(a)), ["function", "function", "function"]);
  assert.equal(c.handlers.get("seekto"), null);
  const m = fakeSession();
  syncMediaSession(m.ms, (t) => ({ title: t }), info({ canControl: false, playing: false }));
  assert.equal(m.ms.playbackState, "paused");
  assert.ok([...m.handlers.values()].every((v) => v === null), "a member must not be able to act on the room from a media key");
});

test("media session: leaving the room clears it, and a missing session is fine", () => {
  const c = fakeSession();
  syncMediaSession(c.ms, (t) => ({ title: t }), info());
  syncMediaSession(c.ms, (t) => ({ title: t }), info({ title: null }));
  assert.equal(c.ms.metadata, null);
  assert.equal(c.ms.playbackState, "none");
  assert.ok([...c.handlers.values()].every((v) => v === null));
  assert.doesNotThrow(() => syncMediaSession(null, () => ({}), info()));
});

// ---- wiring --------------------------------------------------------------------------------------------------------
const read = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");

test("wiring: the layer mounts RoomMusic for a music room and joins it without opening a /watch page", () => {
  const layer = read("../components/RoomsLayer.tsx");
  assert.ok(layer.includes("<RoomMusic />") && layer.includes("isMusicRoom(st.view.snapshot)"));
  assert.ok(layer.includes("roomWatchHref(snap)") && !layer.includes("`/watch/${snap"));
  assert.ok(read("../components/RoomInvitesEntry.tsx").includes("roomWatchHref(snap)"));
});

test("wiring: the engine yields the local dock, and Listen together reaches the album page and the queue", () => {
  assert.ok(read("../components/RoomMusic.tsx").includes('getElementById("mh-dock-audio")'));
  assert.ok(read("../app/music/[id]/page.tsx").includes('kind="track"'));
  assert.ok(read("../components/QueuePanel.tsx").includes('kind="track"'));
  assert.ok(read("../components/WatchTogetherButton.tsx").includes("Listen together"));
});
