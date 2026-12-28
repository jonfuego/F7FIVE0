// jest: the music room's queue sheet rendered for real (react-native mocked down to host elements).
// A hidden item (a library this member cannot see, Checker B1) reads "Hidden song" with no duration,
// whatever title the row carries; ordinary rows keep their cleaned title and duration; a controller can
// still remove or move a hidden row.
import React from "react";

jest.mock("react-native", () => ({
  Modal: "Modal",
  Pressable: "Pressable",
  ScrollView: "ScrollView",
  Text: "Text",
  View: "View",
  StyleSheet: { create: <T,>(s: T) => s, hairlineWidth: 1 },
  Platform: { isTV: false, OS: "android" },
}));
jest.mock("@/state/theme", () => ({
  colors: new Proxy({}, { get: () => "#000" }),
  fonts: new Proxy({}, { get: () => "font" }),
  radius: { sm: 4, md: 8, lg: 8, pill: 999 },
  spacing: { xs: 2, sm: 4, md: 8, lg: 12, xl: 16, xxl: 24 },
  MIN_TOUCH: 44,
}));

// eslint-disable-next-line @typescript-eslint/no-require-imports
const TestRenderer = require("react-test-renderer");
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
beforeAll(() => {
  jest.spyOn(console, "error").mockImplementation(() => undefined);
});

/* eslint-disable @typescript-eslint/no-require-imports */
const { RoomQueueSheet } = require("../RoomQueueSheet");
/* eslint-enable @typescript-eslint/no-require-imports */
import type { QueueItem } from "../rooms";

type Node = { type: string; props: Record<string, unknown>; children: (Node | string)[] | null };

function render(el: React.ReactElement): Node {
  let r: { toJSON(): Node } | undefined;
  TestRenderer.act(() => {
    r = TestRenderer.create(el);
  });
  return r!.toJSON();
}

function texts(n: Node, out: string[] = []): string[] {
  for (const c of n.children ?? []) {
    if (typeof c === "string") out.push(c);
    else texts(c, out);
  }
  return out;
}

const row = (id: string, title: string, over: Partial<QueueItem> = {}): QueueItem => ({
  id, media_file_id: `f${id}`, title, duration_ms: 185_000, added_by: null, current: false, ...over,
});
const noop = () => undefined;

const queue: QueueItem[] = [
  row("1", "Now Playing", { current: true }),
  row("2", "Leaked Artist - Leaked Title", { media_file_id: null, duration_ms: 123_000, hidden: true }),
  row("3", "After"),
];

describe("queue sheet and hidden items", () => {
  it("a hidden row reads Hidden song and shows neither the title it carries nor a duration", () => {
    const all = texts(render(React.createElement(RoomQueueSheet, { visible: true, queue, editable: false, onClose: noop, onRemove: noop, onMove: noop })));
    expect(all.filter((t) => t === "Hidden song")).toHaveLength(1);
    expect(all.join("|")).not.toContain("Leaked");
    expect(all).not.toContain("2:03");
    expect(all.filter((t) => t === "3:05")).toHaveLength(2);           // the visible rows keep theirs
    expect(all).toContain("Now Playing");
    expect(all).toContain("After");
  });

  it("a controller can still remove a hidden row", () => {
    const tree = render(React.createElement(RoomQueueSheet, { visible: true, queue, editable: true, onClose: noop, onRemove: noop, onMove: noop }));
    const removes: Node[] = [];
    const walk = (n: Node) => {
      if (n.props.accessibilityLabel === "Remove") removes.push(n);
      for (const c of n.children ?? []) if (typeof c !== "string") walk(c);
    };
    walk(tree);
    expect(removes).toHaveLength(3);
  });
});
