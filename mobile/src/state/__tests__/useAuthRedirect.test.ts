// The root gate's redirect, rendered for real: a navigation that is dropped is asked for again, and the
// asking stops once the screen has moved.
import React from "react";

import { REDIRECT_RETRIES, REDIRECT_RETRY_MS, useAuthRedirect } from "../useAuthRedirect";
import type { AuthRouteStatus } from "../authRoute";

// eslint-disable-next-line @typescript-eslint/no-require-imports
const TestRenderer = require("react-test-renderer");
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function Probe(p: { status: AuthRouteStatus; segments: string[]; replace: (t: "/login" | "/") => void }): null {
  useAuthRedirect(p.status, p.segments, p.replace);
  return null;
}

function mount(props: React.ComponentProps<typeof Probe>) {
  let r: { update: (el: React.ReactElement) => void; unmount: () => void };
  TestRenderer.act(() => {
    r = TestRenderer.create(React.createElement(Probe, props));
  });
  return {
    update: (next: React.ComponentProps<typeof Probe>) => TestRenderer.act(() => r.update(React.createElement(Probe, next))),
    unmount: () => TestRenderer.act(() => r.unmount()),
  };
}

describe("useAuthRedirect", () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  it("signed in and still on the login screen: leaves at once, and asks again if the first try was dropped", () => {
    const replace = jest.fn();
    const m = mount({ status: "signedIn", segments: ["login"], replace });
    expect(replace).toHaveBeenCalledTimes(1);
    expect(replace).toHaveBeenLastCalledWith("/");
    TestRenderer.act(() => jest.advanceTimersByTime(REDIRECT_RETRY_MS));
    expect(replace).toHaveBeenCalledTimes(2);
    TestRenderer.act(() => jest.advanceTimersByTime(REDIRECT_RETRY_MS * 3));
    expect(replace).toHaveBeenCalledTimes(5);
    m.unmount();
  });

  it("stops asking once the screen has left the login screen", () => {
    const replace = jest.fn();
    const m = mount({ status: "signedIn", segments: ["login"], replace });
    m.update({ status: "signedIn", segments: ["(tabs)"], replace });
    const calls = replace.mock.calls.length;
    TestRenderer.act(() => jest.advanceTimersByTime(REDIRECT_RETRY_MS * 10));
    expect(replace).toHaveBeenCalledTimes(calls);
    m.unmount();
  });

  it("gives up after a bounded number of tries", () => {
    const replace = jest.fn();
    const m = mount({ status: "signedOut", segments: ["(tabs)"], replace });
    TestRenderer.act(() => jest.advanceTimersByTime(REDIRECT_RETRY_MS * (REDIRECT_RETRIES + 10)));
    expect(replace).toHaveBeenCalledTimes(1 + REDIRECT_RETRIES);
    expect(replace).toHaveBeenLastCalledWith("/login");
    m.unmount();
  });

  it("does nothing while loading or when already in the right place", () => {
    const replace = jest.fn();
    const a = mount({ status: "loading", segments: [], replace });
    const b = mount({ status: "signedOut", segments: ["login"], replace });
    const c = mount({ status: "signedIn", segments: ["(tabs)"], replace });
    TestRenderer.act(() => jest.advanceTimersByTime(REDIRECT_RETRY_MS * 10));
    expect(replace).not.toHaveBeenCalled();
    a.unmount();
    b.unmount();
    c.unmount();
  });
});
