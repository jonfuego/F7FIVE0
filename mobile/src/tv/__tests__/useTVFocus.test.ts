// useTVFocus, rendered for real with react-test-renderer and Platform / the TV event stream mocked.
// Two things matter: on a TV a view reports focus from the tracker (the native onFocus never fires on
// the old architecture), and on a phone the hook does nothing and starts no listener.
import React from "react";

import { sharedFocusTracker, useTVFocus } from "../useTVFocus";

let mockIsTV = true;
let mockTag: number | null = 41;
let mockListener: ((e: unknown) => void) | null = null;
const mockAddListener = jest.fn((cb: (e: unknown) => void) => {
  mockListener = cb;
  return { remove: jest.fn() };
});

jest.mock("react-native", () => ({
  Platform: {
    get isTV() {
      return mockIsTV;
    },
    OS: "android",
  },
  findNodeHandle: () => mockTag,
  TVEventHandler: { addListener: (cb: (e: unknown) => void) => mockAddListener(cb) },
}));

// eslint-disable-next-line @typescript-eslint/no-require-imports
const TestRenderer = require("react-test-renderer");

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function mount(): { focused: boolean } {
  const seen = { focused: false };
  function Probe(): React.ReactElement {
    const f = useTVFocus();
    seen.focused = f.focused;
    return React.createElement("view", { ref: f.ref });
  }
  TestRenderer.act(() => {
    TestRenderer.create(React.createElement(Probe), { createNodeMock: () => ({}) });
  });
  return seen;
}

// react-test-renderer prints a deprecation notice on every create; silence it so a real failure is not
// buried under it.
beforeAll(() => {
  jest.spyOn(console, "error").mockImplementation(() => undefined);
});
afterAll(() => {
  jest.restoreAllMocks();
});

beforeEach(() => {
  mockIsTV = true;
  mockTag = 41;
});

describe("useTVFocus", () => {
  // First on purpose: nothing has asked for the shared tracker yet, so a listener here would be new.
  it("on a phone it never listens and never reports focus", () => {
    mockIsTV = false;
    const seen = mount();
    expect(mockAddListener).not.toHaveBeenCalled();
    expect(seen.focused).toBe(false);
  });

  it("on a TV, the view reports focus when the stream says its tag took focus, and drops it when another view does", () => {
    const seen = mount();
    expect(mockAddListener).toHaveBeenCalledTimes(1);
    expect(seen.focused).toBe(false);
    TestRenderer.act(() => mockListener?.({ eventType: "focus", tag: 41 }));
    expect(seen.focused).toBe(true);
    TestRenderer.act(() => mockListener?.({ eventType: "focus", tag: 99 }));
    expect(seen.focused).toBe(false);
  });

  it("a different view taking focus does not light this one", () => {
    const seen = mount();
    TestRenderer.act(() => mockListener?.({ eventType: "focus", tag: 7 }));
    expect(seen.focused).toBe(false);
  });

  it("a view that already holds focus when it mounts (hasTVPreferredFocus) starts focused", () => {
    // The stream announced the focus before this view's effect ran.
    mockTag = 55;
    sharedFocusTracker().handle({ eventType: "focus", tag: 55 });
    const seen = mount();
    expect(seen.focused).toBe(true);
  });
});
