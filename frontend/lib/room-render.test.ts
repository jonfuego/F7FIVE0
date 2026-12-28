// node:test: the room UI, rendered to strings (React server render, no DOM) with the
// injection payloads from spec 10.3 in every display name and title, and the
// transport rules for a room. Also the grep gate: nothing under components, app or
// lib may use an HTML-injection API (the whole tree is clean today, so the gate
// scans all of it rather than a list).
//
// Run: node --import ./scripts/register-ts-loader.mjs --test lib/room-render.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { RoomInviteToast } from "../components/RoomInviteToast.tsx";
import { RoomInvitesList } from "../components/RoomInvitesList.tsx";
import { RoomBar, type RoomBarActions } from "../components/RoomBar.tsx";
import { RoomsCard } from "../components/admin/RoomsCard.tsx";
import { VideoTransport } from "../components/VideoTransport.tsx";
import { NAME_MAX, TITLE_MAX, cleanName, cleanTitle } from "./room-text.ts";
import type { RoomMember, RoomSnapshot } from "./rooms.ts";

const PAYLOADS = [
  "<img src=x onerror=alert(1)>",
  "<script>alert(1)</script>",
  "javascript:alert(1)",
  "\"'><svg onload=1>",
];

const FORBIDDEN = ["<img src=x", "<script>alert", "<svg onload", "\"'><svg", "href=\"javascript:"];

function tags(html: string): string[] {
  return [...new Set([...html.matchAll(/<([a-z][a-z0-9]*)/gi)].map((m) => m[1].toLowerCase()))].sort();
}

function reactEscape(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#x27;");
}

function assertInert(html: string, payload: string, where: string) {
  for (const bad of FORBIDDEN) assert.equal(html.includes(bad), false, `${where}: raw ${bad}`);
  // the payload shows up whole, as visible text, the way React escapes it
  assert.ok(html.includes(reactEscape(payload)), `${where}: payload not shown as text`);
}

const member = (over: Partial<RoomMember>): RoomMember => ({
  id: "u1",
  display_name: "Ann",
  role: "member",
  can_control: false,
  has_control: false,
  presence: "here",
  sync: "ready",
  ...over,
});

function snapshot(over: { title?: string; members?: RoomMember[]; isHost?: boolean; hasControl?: boolean } = {}): RoomSnapshot {
  return {
    room: {
      id: "r1",
      host_user_id: "u0",
      media_file_id: "m1",
      media_kind: "movie",
      title: over.title ?? "Heat (1995)",
      state: "open",
      everyone_controls: false,
      max_members: 6,
    },
    state: {
      room_id: "r1", rev: 3, playing: true, anchor_pos_ms: 0, anchor_server_ms: 0,
      media_file_id: "m1", hold: null, cmd: null, by_user_id: null, server_ms: 0,
    },
    members: over.members ?? [member({ id: "u0", display_name: "Host", role: "host", has_control: true }), member({})],
    me: { user_id: "u0", is_host: over.isHost ?? true, has_control: over.hasControl ?? true },
  };
}

const noop = () => {};
const actions: RoomBarActions = {
  leave: noop, end: noop, setControl: noop, setEveryone: noop, makeHost: noop, remove: noop, next: noop,
};

// ---- payloads render as text, cleaned, in every place a name or title shows --------------------

for (const payload of PAYLOADS) {
  test(`invite toast: ${payload.slice(0, 14)} renders as text and creates no element`, () => {
    const html = renderToStaticMarkup(
      h(RoomInviteToast, {
        invite: { room_id: "r1", host: { id: "h", display_name: payload }, title: payload, media_kind: "movie" },
        onJoin: noop,
        onDecline: noop,
      }),
    );
    assertInert(html, payload, "toast");
    assert.deepEqual(tags(html), ["button", "div", "span"]);
    assert.ok(html.includes("invited you to"));
  });

  test(`invites list (gear menu): ${payload.slice(0, 14)} renders as text and creates no element`, () => {
    const html = renderToStaticMarkup(
      h(RoomInvitesList, {
        invites: [{ room_id: "r1", host: { id: "h", display_name: payload }, title: payload, media_kind: "movie" }],
        onJoin: noop,
        onDecline: noop,
      }),
    );
    assertInert(html, payload, "invites list");
    assert.deepEqual(tags(html), ["button", "li", "span", "ul"]);
  });

  test(`RoomBar and member list: ${payload.slice(0, 14)} renders as text and creates no element`, () => {
    const html = renderToStaticMarkup(
      h(RoomBar, {
        snapshot: snapshot({ title: payload, members: [member({ id: "u0", display_name: payload, role: "host" }), member({ display_name: payload })] }),
        actions,
      }),
    );
    assertInert(html, payload, "room bar");
    // only the tags the component itself draws (the member menu and its icons included)
    assert.deepEqual(
      tags(html).filter((t) => !["button", "details", "div", "input", "label", "li", "section", "span", "summary", "ul", "svg", "path", "line", "circle", "g", "polyline", "rect"].includes(t)),
      [],
    );
  });

  test(`admin Rooms card: ${payload.slice(0, 14)} renders as text and creates no element`, () => {
    const html = renderToStaticMarkup(
      h(RoomsCard, {
        rooms: [{ id: "r1", host: { id: "h", display_name: payload }, title: payload, media_kind: "movie", state: "open", ended_reason: null, members: 2, created_at: null, ended_at: null }],
        settings: { enabled: true, max_members: 6 },
        onSettings: noop,
        onEnd: noop,
      }),
    );
    assertInert(html, payload, "admin card");
    assert.deepEqual(tags(html), ["button", "div", "input", "label", "section", "table", "tbody", "td", "th", "thead", "tr"]);
  });
}

test("every place cleans: bidi, zero-width, control characters and length (the cleaner is the second layer)", () => {
  const dirty = "A\u202Eb\u200Bc\u0000d\ne\u2066f";
  assert.equal(cleanName(dirty), "Abcdef");
  assert.equal(cleanName("x".repeat(10_000)).length, NAME_MAX);
  assert.equal(cleanTitle("t".repeat(10_000)).length, TITLE_MAX);
  assert.equal(cleanName("   "), "Someone");
  assert.equal(cleanTitle(null), "Untitled");
  const long = "n".repeat(10_000);
  const toast = renderToStaticMarkup(
    h(RoomInviteToast, {
      invite: { room_id: "r", host: { id: "h", display_name: `${dirty}${long}` }, title: `${dirty}${long}`, media_kind: "movie" },
      onJoin: noop,
      onDecline: noop,
    }),
  );
  assert.equal(/[\u202E\u200B\u0000\u2066]/.test(toast), false);
  assert.ok(toast.length < 1000, `toast html is ${toast.length} chars: the 10 000 character token must be cut`);
  const bar = renderToStaticMarkup(
    h(RoomBar, { snapshot: snapshot({ title: `${dirty}${long}`, members: [member({ id: "u0", display_name: `${dirty}${long}`, role: "host" })] }), actions }),
  );
  assert.equal(/[\u202E\u200B\u0000\u2066]/.test(bar), false);
  assert.ok(bar.length < 4000, `room bar html is ${bar.length} chars`);
  const card = renderToStaticMarkup(
    h(RoomsCard, {
      rooms: [{ id: "r", host: { id: "h", display_name: long }, title: long, media_kind: "movie", state: "open", ended_reason: null, members: 1, created_at: null, ended_at: null }],
      settings: { enabled: false, max_members: 6 },
      onSettings: noop,
      onEnd: noop,
    }),
  );
  assert.ok(card.length < 4000, `admin card html is ${card.length} chars`);
});

test("a ZWJ emoji sequence and a lone surrogate-safe cut: no broken characters", () => {
  const family = "👨‍👩‍👧";
  const out = cleanName(family + "x".repeat(100));
  assert.equal(out.length > 0 && out.length <= NAME_MAX * 2, true);
  assert.equal(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])/.test(out), false);
});

// ---- the member menu follows the host rules ---------------------------------------------------------

test("the host sees Can control, Make host and Remove for another member; a member sees none", () => {
  const host = renderToStaticMarkup(h(RoomBar, { snapshot: snapshot(), actions }));
  for (const label of ["Can control", "Make host", "Remove", "Everyone can control", "End room", "Leave"]) {
    assert.ok(host.includes(label), `host: ${label}`);
  }
  const guest = renderToStaticMarkup(
    h(RoomBar, { snapshot: snapshot({ isHost: false, hasControl: false }), actions }),
  );
  for (const label of ["Can control", "Make host", "Remove", "Everyone can control", "End room"]) {
    assert.equal(guest.includes(label), false, `member: ${label}`);
  }
  assert.ok(guest.includes("Leave"));
});

test("the member menu opens up (the bar is at the bottom of the page), before any JS measures it", () => {
  const html = renderToStaticMarkup(h(RoomBar, { snapshot: snapshot(), actions }));
  const panel = html.match(/<div[^>]*data-testid="room-member-menu"[^>]*>/);
  assert.ok(panel, "member menu panel is marked");
  assert.match(panel[0], /data-placement="up"/);
  // anchored above the ⋯ button, not below it
  assert.match(panel[0], /\bbottom-full\b/);
  assert.doesNotMatch(panel[0], /\btop-full\b/);
});

test("status icons: buffering and away members are marked, ready ones are not", () => {
  const html = renderToStaticMarkup(
    h(RoomBar, {
      snapshot: snapshot({ members: [member({ id: "u0", role: "host" }), member({ id: "u2", display_name: "Bo", sync: "buffering" }), member({ id: "u3", display_name: "Cy", presence: "away" })] }),
      actions,
    }),
  );
  assert.ok(html.includes('aria-label="Buffering"'));
  assert.ok(html.includes('aria-label="Away"'));
  assert.equal((html.match(/role="img"/g) ?? []).length, 2);
});

// ---- the transport in a room ------------------------------------------------------------------------

function transport(room: Parameters<typeof VideoTransport>[0]["room"]): string {
  return renderToStaticMarkup(h(VideoTransport, { videoEl: null, durationSec: 600, room }));
}

test("transport: not in a room it is the normal player", () => {
  const html = transport(null);
  assert.ok(html.includes('aria-label="Play"'));
  assert.ok(html.includes('aria-label="Seek"'));
});

test("transport: a room member without control gets no play, pause or seek controls at all", () => {
  const html = transport({ hasControl: false, onTogglePlay: noop, onSeek: noop });
  assert.equal(html.includes('aria-label="Play"'), false);
  assert.equal(html.includes('aria-label="Pause"'), false);
  assert.equal(html.includes('aria-label="Seek"'), false);
  assert.equal(html.includes('role="slider"'), false);
  // volume and fullscreen stay
  assert.ok(html.includes('aria-label="Volume"'));
  assert.ok(html.includes('aria-label="Fullscreen"'));
});

test("transport: a member with control has them (granting shows, revoking removes)", () => {
  const html = transport({ hasControl: true, onTogglePlay: noop, onSeek: noop });
  assert.ok(html.includes('aria-label="Play"'));
  assert.ok(html.includes('aria-label="Seek"'));
});

// ---- grep gate ---------------------------------------------------------------------------------------

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === ".next") continue;
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else if (/\.(ts|tsx)$/.test(name) && !/\.test\.ts$/.test(name)) out.push(p);
  }
  return out;
}

test("grep gate: no HTML-injection API anywhere under components, app or lib", () => {
  const root = fileURLToPath(new URL("..", import.meta.url));
  const hits: string[] = [];
  for (const top of ["components", "app", "lib"]) {
    for (const file of walk(join(root, top))) {
      // lib/room-chat.ts and components/RoomChat.tsx (Range D) are in this tree.
      if (/dangerouslySetInnerHTML|innerHTML|insertAdjacentHTML/.test(readFileSync(file, "utf8"))) {
        hits.push(relative(root, file));
      }
    }
  }
  assert.deepEqual(hits, []);
});

test("grep gate: the room components exist and are in the scanned tree", () => {
  const root = fileURLToPath(new URL("..", import.meta.url));
  const files = walk(join(root, "components")).map((f) => relative(root, f).replace(/\\/g, "/"));
  for (const f of ["components/RoomBar.tsx", "components/RoomInviteToast.tsx", "components/RoomInvitesList.tsx", "components/admin/RoomsCard.tsx", "components/GearMenu.tsx", "components/RoomChat.tsx"]) {
    assert.ok(files.includes(f), f);
  }
});
