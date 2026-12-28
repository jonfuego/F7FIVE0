// Display names and titles with the spec 10.3 injection payloads render as plain text (Range C
// acceptance 6): the phone invite banner, the Account Invites row and its list, the TV banner and the
// member strip, rendered for real with react-native mocked down to host elements. Each payload must
// arrive only as a string child of a Text element, never as a prop that could carry markup or a link,
// and the room UI may not use any web-view or HTML API. Also the shared cleaner cases
// (frontend/lib/room-text.cases.json, the same file the server and web test against).
import { readdirSync, readFileSync } from "fs";
import { join } from "path";
import React from "react";

import { cleanName, cleanTitle, NAME_MAX, TITLE_MAX } from "../roomText";
import type { RoomInvite, RoomMember } from "../rooms";

jest.mock("react-native", () => ({
  Pressable: "Pressable",
  ScrollView: "ScrollView",
  Text: "Text",
  View: "View",
  StyleSheet: { create: <T,>(s: T) => s, hairlineWidth: 1 },
  Platform: { isTV: false, OS: "android" },
}));
jest.mock("@/tv/TVPressable", () => ({ TVPressable: "TVPressable" }));
jest.mock("@/state/theme", () => ({
  colors: new Proxy({}, { get: () => "#000" }),
  fonts: new Proxy({}, { get: () => "font" }),
  radius: { sm: 4, md: 8, lg: 8, pill: 999 },
  spacing: { xs: 2, sm: 4, md: 8, lg: 12, xl: 16, xxl: 24 },
  typography: { body: {}, label: {}, caption: {} },
  MIN_TOUCH: 44,
}));

// eslint-disable-next-line @typescript-eslint/no-require-imports
const TestRenderer = require("react-test-renderer");
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
beforeAll(() => {
  jest.spyOn(console, "error").mockImplementation(() => undefined);
});

/* eslint-disable @typescript-eslint/no-require-imports */
const { InviteBanner } = require("../InviteBanner");
const { InviteList } = require("../InviteList");
const { InvitesRow } = require("../InvitesRow");
const { TVInviteBanner } = require("../TVInviteBanner");
const { RoomMemberStrip } = require("../RoomMemberStrip");
/* eslint-enable @typescript-eslint/no-require-imports */

const PAYLOADS = [
  "<img src=x onerror=alert(1)>",
  "<script>alert(1)</script>",
  "javascript:alert(1)",
  "\"'><svg onload=1>",
];
const HOSTS = new Set(["View", "Text", "Pressable", "ScrollView", "TVPressable"]);
const FORBIDDEN_PROPS = ["dangerouslySetInnerHTML", "source", "href", "html", "uri"];

type Node = { type: string; props: Record<string, unknown>; children: (Node | string)[] | null };

function render(el: React.ReactElement): Node {
  let r: { toJSON(): Node } | undefined;
  TestRenderer.act(() => {
    r = TestRenderer.create(el);
  });
  return r!.toJSON();
}

/** Every string child, with the type of its parent element. */
function texts(n: Node, out: { parent: string; text: string }[] = []): { parent: string; text: string }[] {
  for (const c of n.children ?? []) {
    if (typeof c === "string") out.push({ parent: n.type, text: c });
    else texts(c, out);
  }
  return out;
}

function walk(n: Node, fn: (n: Node) => void): void {
  fn(n);
  for (const c of n.children ?? []) if (typeof c !== "string") walk(c, fn);
}

/** The payload reached the tree only as Text children (cleaned, so whitespace may be collapsed). */
function assertPlain(tree: Node, payload: string): void {
  const expected = cleanName(payload);
  const all = texts(tree);
  expect(all.some((t) => t.text.includes(expected))).toBe(true);
  for (const t of all) expect(t.parent).toBe("Text");
  walk(tree, (n) => {
    expect(HOSTS.has(n.type)).toBe(true);
    for (const k of FORBIDDEN_PROPS) expect(n.props[k]).toBeUndefined();
    for (const [k, v] of Object.entries(n.props)) {
      if (k === "accessibilityLabel" || typeof v !== "string") continue;
      // No payload ends up in any other string prop (style keys, roles and test ids are fixed).
      expect(v.includes(payload)).toBe(false);
    }
  });
}

const invite = (p: string): RoomInvite => ({
  room_id: "r1",
  host: { id: "u1", display_name: p },
  title: p,
  media_kind: "movie",
});
const member = (p: string, over: Partial<RoomMember> = {}): RoomMember => ({
  id: `m-${p}`,
  display_name: p,
  role: "member",
  can_control: false,
  has_control: false,
  presence: "here",
  sync: "ready",
  ...over,
});
const noop = () => undefined;

describe.each(PAYLOADS)("payload %s", (p) => {
  it("phone invite banner", () => {
    const tree = render(React.createElement(InviteBanner, { invite: invite(p), onJoin: noop, onDecline: noop }));
    assertPlain(tree, p);
    expect(texts(tree).map((t) => t.text)).toContain(`${cleanName(p)} invited you to ${cleanTitle(p)}`);
  });

  it("Account Invites list behind the row", () => {
    const tree = render(React.createElement(InviteList, { invites: [invite(p)], onJoin: noop, onDecline: noop }));
    assertPlain(tree, p);
  });

  it("TV invite banner", () => {
    assertPlain(render(React.createElement(TVInviteBanner, { invite: invite(p), onJoin: noop, onDecline: noop })), p);
  });

  it("member strip (phone and TV), with host and status marks", () => {
    const snapshot = {
      members: [member(p, { role: "host" }), member(`${p}2`, { presence: "away" }), member(`${p}3`, { sync: "buffering" })],
    };
    for (const size of ["phone", "tv"] as const) {
      const tree = render(React.createElement(RoomMemberStrip, { snapshot, size }));
      assertPlain(tree, p);
      const all = texts(tree).map((t) => t.text);
      expect(all).toContain("Host");
    }
  });
});

describe("the Account Invites row", () => {
  it("shows its own count, hidden at zero", () => {
    const withCount = texts(render(React.createElement(InvitesRow, { count: 3, onPress: noop }))).map((t) => t.text);
    expect(withCount).toEqual(["Invites", "3"]);
    const none = texts(render(React.createElement(InvitesRow, { count: 0, onPress: noop }))).map((t) => t.text);
    expect(none).toEqual(["Invites"]);
  });
});

describe("shared cleaner cases", () => {
  const cases: { in: string; name: string; title: string }[] = JSON.parse(
    readFileSync(join(__dirname, "..", "..", "..", "..", "frontend", "lib", "room-text.cases.json"), "utf8"),
  );
  it("has cases", () => expect(cases.length).toBeGreaterThan(0));
  it.each(cases.map((c, i) => [i, c] as const))("case %i", (_i, c) => {
    expect(cleanName(c.in)).toBe(c.name);
    expect(cleanTitle(c.in)).toBe(c.title);
  });
  it("limits", () => {
    expect([...cleanName("x".repeat(500))].length).toBe(NAME_MAX);
    expect([...cleanTitle("x".repeat(500))].length).toBe(TITLE_MAX);
  });
});

describe("grep gate: no HTML or web-view rendering in the room UI", () => {
  const dir = join(__dirname, "..");
  const files = readdirSync(dir).filter((f) => /\.(ts|tsx)$/.test(f));
  it.each(files)("%s", (f) => {
    const src = readFileSync(join(dir, f), "utf8");
    expect(src).not.toMatch(/dangerouslySetInnerHTML|WebView|react-native-render-html|innerHTML/);
  });
});
