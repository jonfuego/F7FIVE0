import { REMOTE_BACK_SEC, REMOTE_FORWARD_SEC, remoteAction } from "../tvRemote";

describe("remoteAction", () => {
  it("Play/Pause toggles, Play and Pause set, whether or not the controls are showing", () => {
    for (const visible of [true, false]) {
      expect(remoteAction("playPause", visible)).toBe("togglePause");
      expect(remoteAction("play", visible)).toBe("resume");
      expect(remoteAction("pause", visible)).toBe("pause");
    }
  });

  it("fast-forward and rewind jump like the on-screen buttons", () => {
    expect(remoteAction("fastForward", false)).toBe("forward");
    expect(remoteAction("rewind", true)).toBe("back");
    expect(REMOTE_FORWARD_SEC).toBe(30);
    expect(REMOTE_BACK_SEC).toBe(10);
  });

  it("an arrow or Select brings hidden controls back, and leaves visible ones to focus", () => {
    for (const k of ["up", "down", "left", "right", "select"]) {
      expect(remoteAction(k, false)).toBe("show");
      expect(remoteAction(k, true)).toBeNull();
    }
  });

  it("any other key does nothing", () => {
    expect(remoteAction("menu", false)).toBeNull();
    expect(remoteAction(undefined, false)).toBeNull();
    expect(remoteAction("blur", true)).toBeNull();
  });
});
