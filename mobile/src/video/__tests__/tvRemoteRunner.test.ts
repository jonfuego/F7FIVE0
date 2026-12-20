// A whole key sequence through the remote mapping and the runner, with fake timers: the player's
// remote behaviour without a device.
import { remoteActions, type RemoteContext, type RemoteEvent } from "../tvRemote";
import { createHoldSeek, runRemoteAction, type RemoteIO } from "../tvRemoteRunner";

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

function player() {
  const state = { position: 600, paused: false, controls: false, hideKicks: 0, seekZone: false };
  const hold = createHoldSeek((d) => io.seekBy(d), 350);
  const io: RemoteIO = {
    show: () => {
      state.controls = true;
      state.hideKicks += 1;
    },
    kick: () => {
      state.hideKicks += 1;
    },
    togglePause: () => {
      state.paused = !state.paused;
    },
    setPaused: (p) => {
      state.paused = p;
    },
    seekBy: (d) => {
      state.position += d;
    },
    startHold: hold.start,
    stopHold: hold.stop,
  };
  const key = (evt: RemoteEvent) => {
    const ctx: RemoteContext = { controlsVisible: state.controls, seekZone: state.seekZone, focusOwned: false };
    for (const a of remoteActions(evt, ctx)) runRemoteAction(a, io);
  };
  return { state, key, hold };
}

describe("remote key sequences", () => {
  it("Right, Right, Left from the picture alone: +10, +10, -10, and the controls come up", () => {
    const p = player();
    p.key({ eventType: "right", eventKeyAction: 1 });
    p.key({ eventType: "right", eventKeyAction: 1 });
    p.key({ eventType: "left", eventKeyAction: 1 });
    expect(p.state.position).toBe(610);
    expect(p.state.controls).toBe(true);
  });

  it("Select pauses, Select again resumes (with the controls hidden, then shown on the seek row the focused button takes over)", () => {
    const p = player();
    p.key({ eventType: "select", eventKeyAction: 1 });
    expect(p.state.paused).toBe(true);
    expect(p.state.controls).toBe(true);
    // The controls are up and the remote is on the play button: Select is the button's, not the handler's.
    p.state.seekZone = true;
    p.key({ eventType: "select", eventKeyAction: 1 });
    expect(p.state.paused).toBe(true);
    p.key({ eventType: "playPause", eventKeyAction: 1 });
    expect(p.state.paused).toBe(false);
  });

  it("holding Right repeats every 350 ms until the key comes up", () => {
    const p = player();
    p.key({ eventType: "longRight", eventKeyAction: 0 });
    expect(p.state.position).toBe(610);
    jest.advanceTimersByTime(350 * 3);
    expect(p.state.position).toBe(640);
    p.key({ eventType: "longRight", eventKeyAction: 1 });
    jest.advanceTimersByTime(5000);
    expect(p.state.position).toBe(640);
    expect(p.hold.running()).toBe(false);
  });

  it("holding Left rewinds, and starting a second hold replaces the first (never two timers)", () => {
    const p = player();
    p.key({ eventType: "longLeft", eventKeyAction: 0 });
    // With the controls now up and focus off the seek row, a second Left start is focus's, not a seek.
    p.key({ eventType: "longLeft", eventKeyAction: 0 });
    expect(p.state.position).toBe(590);
    p.hold.start(-10);
    jest.advanceTimersByTime(350);
    // Two starts (-10 each) plus one repeat from the single live timer.
    expect(p.state.position).toBe(600 - 30);
    p.key({ eventType: "longLeft", eventKeyAction: 1 });
    expect(p.hold.running()).toBe(false);
  });

  it("any key wakes hidden controls, and Up / Down with them up only keep them up", () => {
    const p = player();
    p.key({ eventType: "up", eventKeyAction: 1 });
    expect(p.state.controls).toBe(true);
    const kicks = p.state.hideKicks;
    p.key({ eventType: "down", eventKeyAction: 1 });
    expect(p.state.hideKicks).toBe(kicks + 1);
    expect(p.state.position).toBe(600);
  });
});

describe("createHoldSeek", () => {
  it("stop() is safe when nothing is running, and does not fire again", () => {
    const seen: number[] = [];
    const h = createHoldSeek((d) => seen.push(d), 100);
    h.stop();
    h.start(10);
    jest.advanceTimersByTime(250);
    h.stop();
    jest.advanceTimersByTime(1000);
    expect(seen).toEqual([10, 10, 10]);
  });
});
