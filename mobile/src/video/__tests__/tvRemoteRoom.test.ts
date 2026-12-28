// tvRemote in a Watch Together room (spec Range C acceptance 1): for every key, without control the room
// path never acts on the local playhead (only shows / keeps up the controls), and with control the same
// key becomes a room command. The runner is checked against a recording RemoteIO.
import { LOCAL_PLAYBACK_KINDS, remoteActions, toRoomActions, type RemoteAction, type RemoteContext } from "../tvRemote";
import { runRemoteAction, type RemoteIO } from "../tvRemoteRunner";

const base: RemoteContext = { controlsVisible: false, seekZone: false, focusOwned: false };
const contexts: RemoteContext[] = [
  base,
  { controlsVisible: true, seekZone: true, focusOwned: false },
  { controlsVisible: true, seekZone: false, focusOwned: false },
  { controlsVisible: true, seekZone: false, focusOwned: true },
];
const KEYS: [string, number][] = [
  ["playPause", 1],
  ["play", 1],
  ["pause", 1],
  ["fastForward", 1],
  ["rewind", 1],
  ["left", 1],
  ["right", 1],
  ["select", 1],
  ["longLeft", 0],
  ["longLeft", 1],
  ["longRight", 0],
  ["longRight", 1],
];

function recorder(): { io: RemoteIO; calls: string[] } {
  const calls: string[] = [];
  const io: RemoteIO = {
    show: () => calls.push("show"),
    kick: () => calls.push("kick"),
    togglePause: () => calls.push("LOCAL togglePause"),
    setPaused: (p) => calls.push(`LOCAL setPaused ${p}`),
    seekBy: (d) => calls.push(`LOCAL seekBy ${d}`),
    startHold: (d) => calls.push(`LOCAL startHold ${d}`),
    stopHold: () => calls.push("LOCAL stopHold"),
    roomCommand: (c) => calls.push(`room ${JSON.stringify(c)}`),
  };
  return { io, calls };
}

function run(actions: RemoteAction[]): string[] {
  const r = recorder();
  for (const a of actions) runRemoteAction(a, r.io);
  return r.calls;
}

const press = (k: string, action: number, ctx: RemoteContext) => remoteActions({ eventType: k, eventKeyAction: action }, ctx);

describe("tvRemote in a room without control", () => {
  it.each(KEYS)("%s (action %i) never acts locally and sends nothing", (k, action) => {
    for (const ctx of contexts) {
      const calls = run(press(k, action, { ...ctx, room: { hasControl: false } }));
      expect(calls.filter((c) => c.startsWith("LOCAL") || c.startsWith("room"))).toEqual([]);
    }
  });

  it("still wakes the controls", () => {
    expect(run(press("playPause", 1, { ...base, room: { hasControl: false } }))).toEqual(["show"]);
  });
});

describe("tvRemote in a room with control", () => {
  const ctl = { ...base, room: { hasControl: true } };
  it("play/pause keys become room commands", () => {
    expect(run(press("playPause", 1, ctl))).toEqual(['room {"cmd":"toggle"}', "show"]);
    expect(run(press("play", 1, ctl))).toEqual(['room {"cmd":"play"}', "kick"]);
    expect(run(press("pause", 1, ctl))).toEqual(['room {"cmd":"pause"}', "show"]);
    expect(run(press("select", 1, ctl))).toEqual(['room {"cmd":"toggle"}', "show"]);
  });

  it("seek keys become one room seek each", () => {
    expect(run(press("left", 1, ctl))).toEqual(['room {"cmd":"seekBy","deltaSec":-10}', "show"]);
    expect(run(press("right", 1, ctl))).toEqual(['room {"cmd":"seekBy","deltaSec":10}', "show"]);
    expect(run(press("fastForward", 1, ctl))).toEqual(['room {"cmd":"seekBy","deltaSec":30}', "show"]);
    expect(run(press("rewind", 1, ctl))).toEqual(['room {"cmd":"seekBy","deltaSec":-10}', "show"]);
  });

  it("a long press is one seek at the start, nothing at the release", () => {
    expect(run(press("longRight", 0, ctl))).toEqual(['room {"cmd":"seekBy","deltaSec":10}', "show"]);
    expect(run(press("longRight", 1, ctl))).toEqual(["kick"]);
  });

  it.each(KEYS)("%s (action %i) never acts locally", (k, action) => {
    for (const ctx of contexts) {
      const calls = run(press(k, action, { ...ctx, room: { hasControl: true } }));
      expect(calls.filter((c) => c.startsWith("LOCAL"))).toEqual([]);
    }
  });
});

describe("outside a room nothing changes", () => {
  it("the same keys still act locally", () => {
    expect(run(press("playPause", 1, base))).toEqual(["LOCAL togglePause", "show"]);
    expect(run(press("left", 1, { ...base, room: null }))).toEqual(["LOCAL seekBy -10", "show"]);
  });
});

describe("negative control: a room mapping that pauses locally fails", () => {
  it("a variant passing togglePause through in a room is caught by the no-local check", () => {
    const leaky = (actions: RemoteAction[], hasControl: boolean) =>
      actions.flatMap((a) => (a.kind === "togglePause" ? [a] : toRoomActions([a], hasControl)));
    const calls = run(leaky(press("playPause", 1, base), false));
    expect(calls.filter((c) => c.startsWith("LOCAL"))).not.toEqual([]);
    expect(LOCAL_PLAYBACK_KINDS.has("togglePause")).toBe(true);
  });
});
