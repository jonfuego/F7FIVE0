// TV player: when the next episode starts by itself (credits countdown, end of file, Skip credits) the
// controls stay hidden until the viewer presses something on the remote. Platform.isTV is mocked; the
// phone's player always shows its controls as before.
import { readFileSync } from "fs";
import { join } from "path";
import { controlsMayAutoShow, initialControlsVisible, isAutoStart } from "../tvAutoStart";

let mockIsTV = true;
jest.mock("react-native", () => ({
  Platform: {
    get isTV() {
      return mockIsTV;
    },
    OS: "android",
  },
}));


const mobile = join(__dirname, "..", "..", "..");
const flat = (rel: string): string => readFileSync(join(mobile, rel), "utf8").replace(/\s+/g, " ");

describe("TV controls after the next episode auto-starts", () => {
  beforeEach(() => {
    mockIsTV = true;
  });

  it("start hidden, and stay hidden when the picture loads or a marker begins", () => {
    expect(initialControlsVisible(true)).toBe(false);
    expect(controlsMayAutoShow(true, false)).toBe(false);
  });

  it("show once the viewer has pressed a remote key", () => {
    expect(controlsMayAutoShow(true, true)).toBe(true);
  });

  it("a normal start (not an auto-start) shows them as before", () => {
    expect(initialControlsVisible(false)).toBe(true);
    expect(controlsMayAutoShow(false, false)).toBe(true);
  });

  it("the phone is unchanged: controls always show", () => {
    mockIsTV = false;
    expect(initialControlsVisible(true)).toBe(true);
    expect(controlsMayAutoShow(true, false)).toBe(true);
  });

  it("the route flag is read from the auto param", () => {
    expect(isAutoStart("1")).toBe(true);
    expect(isAutoStart(undefined)).toBe(false);
    expect(isAutoStart("")).toBe(false);
    expect(isAutoStart("0")).toBe(false);
  });
});

describe("wiring", () => {
  it("the TV screen marks the next episode as an auto-start", () => {
    expect(flat("app-tv/playback.tv.tsx")).toContain("router.replace(`/watch/${nextId}?auto=1`)");
    expect(flat("app-tv/playback.tv.tsx")).toContain("autoStarted={isAutoStart(auto)}");
  });

  it("the player gates its automatic show-controls paths on the flag", () => {
    const src = flat("src/video/VideoPlayer.tsx");
    expect(src).toContain("useState(initialControlsVisible(autoStarted))");
    expect(src).toContain("if (controlsMayAutoShow(autoStarted, remoteTouched.current)) setControlsVisible(true);");
    expect(src).toContain("remoteTouched.current = true;");
  });
});
