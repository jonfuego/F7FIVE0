import { REMOTE_BACK_SEC, REMOTE_FORWARD_SEC, REMOTE_HOLD_INTERVAL_MS, REMOTE_SEEK_SEC, remoteActions, type RemoteContext } from "../tvRemote";

const hidden: RemoteContext = { controlsVisible: false, seekZone: false, focusOwned: false };
const onSeekRow: RemoteContext = { controlsVisible: true, seekZone: true, focusOwned: false };
const onButtons: RemoteContext = { controlsVisible: true, seekZone: false, focusOwned: false };
const inPanel: RemoteContext = { controlsVisible: true, seekZone: false, focusOwned: true };

const press = (eventType: string, ctx: RemoteContext, eventKeyAction = 1) => remoteActions({ eventType, eventKeyAction }, ctx);

describe("Centre and Play/Pause toggle", () => {
  it("Select with the controls hidden toggles pause and shows the controls", () => {
    expect(press("select", hidden)).toEqual([{ kind: "togglePause" }, { kind: "show" }]);
  });

  it("Select with the controls up is the focused button's, so the player does nothing but keep them up", () => {
    expect(press("select", onSeekRow)).toEqual([{ kind: "kick" }]);
    expect(press("select", onButtons)).toEqual([{ kind: "kick" }]);
  });

  it("the Play/Pause key toggles whatever has focus, and Play / Pause set it", () => {
    for (const ctx of [hidden, onSeekRow, onButtons, inPanel]) {
      expect(press("playPause", ctx)).toEqual([{ kind: "togglePause" }, { kind: "show" }]);
    }
    expect(press("play", hidden)).toEqual([{ kind: "resume" }, { kind: "kick" }]);
    expect(press("pause", hidden)).toEqual([{ kind: "pause" }, { kind: "show" }]);
  });
});

describe("Left and Right seek 10 seconds", () => {
  it("a press with the controls hidden seeks and shows the controls", () => {
    expect(REMOTE_SEEK_SEC).toBe(10);
    expect(press("left", hidden)).toEqual([{ kind: "seek", deltaSec: -10 }, { kind: "show" }]);
    expect(press("right", hidden)).toEqual([{ kind: "seek", deltaSec: 10 }, { kind: "show" }]);
  });

  it("a press on the seek row seeks too", () => {
    expect(press("right", onSeekRow)).toEqual([{ kind: "seek", deltaSec: 10 }, { kind: "show" }]);
    expect(press("left", onSeekRow)).toEqual([{ kind: "seek", deltaSec: -10 }, { kind: "show" }]);
  });

  it("on the track buttons Left / Right move focus between them: no seek", () => {
    expect(press("left", onButtons)).toEqual([{ kind: "kick" }]);
    expect(press("right", onButtons)).toEqual([{ kind: "kick" }]);
  });

  it("holding starts a repeat on the way down and stops it on the way up", () => {
    expect(press("longRight", hidden, 0)).toEqual([{ kind: "seekStart", deltaSec: 10 }, { kind: "show" }]);
    expect(press("longRight", hidden, 1)).toEqual([{ kind: "seekStop" }, { kind: "kick" }]);
    expect(press("longLeft", onSeekRow, 0)).toEqual([{ kind: "seekStart", deltaSec: -10 }, { kind: "show" }]);
    expect(press("longLeft", onSeekRow, 1)).toEqual([{ kind: "seekStop" }, { kind: "kick" }]);
    expect(REMOTE_HOLD_INTERVAL_MS).toBeGreaterThan(0);
  });

  it("a hold ends the repeat even if focus moved to the buttons mid-hold", () => {
    expect(press("longRight", onButtons, 1)).toEqual([{ kind: "seekStop" }, { kind: "kick" }]);
  });

  it("fast-forward and rewind keys jump 30 s forward and 10 s back", () => {
    expect(press("fastForward", hidden)).toEqual([{ kind: "seek", deltaSec: REMOTE_FORWARD_SEC }, { kind: "show" }]);
    expect(press("rewind", onButtons)).toEqual([{ kind: "seek", deltaSec: -REMOTE_BACK_SEC }, { kind: "show" }]);
  });
});

describe("Up, Down and any key show the controls", () => {
  it("bring hidden controls back", () => {
    for (const k of ["up", "down", "menu", "info", "next", "stop"]) {
      expect(press(k, hidden)).toEqual([{ kind: "show" }]);
    }
  });

  it("with the controls up they belong to focus, and only keep the controls from hiding", () => {
    for (const k of ["up", "down"]) {
      expect(press(k, onSeekRow)).toEqual([{ kind: "kick" }]);
      expect(press(k, onButtons)).toEqual([{ kind: "kick" }]);
    }
  });

  it("a held Up or Down is the same as a press, once", () => {
    expect(press("longDown", hidden, 0)).toEqual([{ kind: "show" }]);
    expect(press("longDown", hidden, 1)).toEqual([]);
    expect(press("longSelect", hidden, 0)).toEqual([{ kind: "togglePause" }, { kind: "show" }]);
    expect(press("longSelect", hidden, 1)).toEqual([]);
  });
});

describe("a panel or the Up Next card owns the keys", () => {
  it("arrows and Select do nothing in the player", () => {
    for (const k of ["up", "down", "left", "right", "select", "longLeft", "longRight"]) {
      expect(press(k, inPanel)).toEqual([]);
    }
  });
});

describe("not remote keys", () => {
  it("focus and blur events, and empty events, do nothing", () => {
    expect(remoteActions({ eventType: "focus" }, hidden)).toEqual([]);
    expect(remoteActions({ eventType: "blur" }, onSeekRow)).toEqual([]);
    expect(remoteActions({}, hidden)).toEqual([]);
    expect(remoteActions(undefined, hidden)).toEqual([]);
    expect(remoteActions(null, hidden)).toEqual([]);
  });
});
