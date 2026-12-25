// useRoomPlayback's own guards (Checker S-2 and B-1), through the real hook with the room context
// faked: command() sends nothing without control (the only client-side guard for the phone's transport
// besides not rendering it), sends source seconds as ms with control, and a room open on another title
// makes the player read-only (bound, not inRoom) until it follows.
import React from "react";

import type { RoomPlayback } from "../useRoomPlayback";

const mockCommand = jest.fn(() => Promise.resolve());
const mockCtx: { view: { snapshot: unknown }; actions: { command: jest.Mock; report: jest.Mock } } = {
  view: { snapshot: null },
  actions: { command: mockCommand, report: jest.fn() },
};
const mockApi = { baseUrlValue: () => "https://f7.test" };

jest.mock("../RoomContext", () => ({ useRoom: () => mockCtx }));
jest.mock("@/state/auth", () => ({ useApi: () => mockApi }));
jest.mock("@/live/liveChannel", () => ({ fetchServerClock: () => new Promise(() => undefined) }));

// eslint-disable-next-line @typescript-eslint/no-require-imports
const TestRenderer = require("react-test-renderer");
// eslint-disable-next-line @typescript-eslint/no-require-imports
const { useRoomPlayback } = require("../useRoomPlayback");
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function snapshot(mediaFileId: string, hasControl: boolean, state = "open"): unknown {
  return {
    room: { id: "r1", state },
    state: { media_file_id: mediaFileId, rev: 1, hold: null },
    me: { has_control: hasControl },
  };
}

function run(mediaFileId = "ep1"): { out: RoomPlayback; follow: jest.Mock; unmount(): void } {
  const follow = jest.fn();
  let out: RoomPlayback | undefined;
  function Probe(): null {
    out = useRoomPlayback({
      mediaFileId,
      controller: { play: jest.fn(), pause: jest.fn(), setRate: jest.fn(), getPosition: () => 0, isPaused: () => false, on: () => () => undefined },
      seekAbs: jest.fn(),
      offsetSec: () => 0,
      ready: false,
      onFollowMedia: follow,
    });
    return null;
  }
  let r: { unmount(): void } | undefined;
  TestRenderer.act(() => {
    r = TestRenderer.create(React.createElement(Probe));
  });
  return { out: out as RoomPlayback, follow, unmount: () => TestRenderer.act(() => r?.unmount()) };
}

beforeEach(() => {
  mockCommand.mockClear();
});

describe("useRoomPlayback.command", () => {
  it("without control sends nothing (play, pause, seek, next)", () => {
    mockCtx.view.snapshot = snapshot("ep1", false);
    const h = run();
    expect(h.out.mode).toBe("room_readonly");
    h.out.command("play");
    h.out.command("pause");
    h.out.command("seek", 120);
    h.out.command("next");
    expect(mockCommand).not.toHaveBeenCalled();
    h.unmount();
  });

  it("with control sends each command, seek in ms and never negative", () => {
    mockCtx.view.snapshot = snapshot("ep1", true);
    const h = run();
    expect(h.out.mode).toBe("room_control");
    h.out.command("pause");
    h.out.command("seek", 12.5);
    h.out.command("seek", -3);
    h.out.command("next");
    expect(mockCommand.mock.calls).toEqual([
      ["pause", undefined],
      ["seek", 12_500],
      ["seek", 0],
      ["next", undefined],
    ]);
    h.unmount();
  });
});

describe("useRoomPlayback room binding", () => {
  it("no room: local, not bound", () => {
    mockCtx.view.snapshot = null;
    const h = run();
    expect(h.out).toMatchObject({ inRoom: false, bound: false, mode: "local" });
    h.unmount();
  });

  it("a room on another title: bound, read-only, commands dropped, and the player follows it", () => {
    mockCtx.view.snapshot = snapshot("ep2", true);
    const h = run("ep1");
    expect(h.out).toMatchObject({ inRoom: false, bound: true, mode: "room_readonly" });
    h.out.command("seek", 5);
    expect(mockCommand).not.toHaveBeenCalled();
    expect(h.follow).toHaveBeenCalledWith("ep2");
    h.unmount();
  });

  it("an ended room binds nothing", () => {
    mockCtx.view.snapshot = snapshot("ep1", true, "ended");
    const h = run();
    expect(h.out).toMatchObject({ inRoom: false, bound: false, mode: "local" });
    h.unmount();
  });
});
