// Checker B-1: in a Watch Together room the player's own surfaces (the Up Next card and its countdown,
// Skip intro, Skip credits, the end of the file) must never advance or seek this player locally. The
// real VideoPlayer is rendered on phone and on TV with react-native and its neighbours mocked down to
// host elements; the room hook is a fake whose command() records what the room would be asked. The
// sweep presses every handler the tree exposes at every interesting playhead, so any local advance
// (onPlayNext) or local seek (the Video ref's seek) still reachable in a room fails the test.
import React from "react";

const mockTv = { on: false };
const mockSeek = jest.fn();
const mockRoom: {
  inRoom: boolean;
  bound: boolean;
  mode: "local" | "room_control" | "room_readonly";
  snapshot: null;
  command: jest.Mock;
} = { inRoom: false, bound: false, mode: "local", snapshot: null, command: jest.fn() };
// Hook results are stable objects, as the real providers' are (a fresh api per render re-signs the stream).
const mockHooks = {
  cast: { isConnected: false, castVideo: () => Promise.resolve(false) },
  receiver: {
    seek: () => Promise.resolve(),
    play: () => Promise.resolve(),
    pause: () => Promise.resolve(),
    streamPosition: null,
    deviceName: null,
  },
  downloads: { itemFor: () => undefined, online: true, bufferOffline: () => undefined },
  api: { request: () => Promise.resolve() },
};
const mockMarkers = [
  { kind: "intro", start_sec: 10, end_sec: 40 },
  { kind: "credits", start_sec: 1000, end_sec: 1100 },
];

jest.mock("react-native", () => ({
  ActivityIndicator: "ActivityIndicator",
  Modal: "Modal",
  Pressable: "Pressable",
  ScrollView: "ScrollView",
  Text: "Text",
  View: "View",
  StyleSheet: { create: <T,>(s: T) => s, absoluteFill: {}, absoluteFillObject: {} },
  Platform: {
    get isTV() {
      return mockTv.on;
    },
    OS: "android",
  },
  useTVEventHandler: () => undefined,
}));
jest.mock("react-native-video", () => ({
  __esModule: true,
  default: "Video",
  SelectedTrackType: { DISABLED: "disabled", INDEX: "index" },
  SelectedVideoTrackType: { RESOLUTION: "resolution" },
  TextTrackType: { VTT: "text/vtt" },
}));
jest.mock("lucide-react-native", () => new Proxy({}, { get: (_t, k) => String(k) }));
const mockQueries: Record<string, { data: unknown }> = {
  streams: { data: { audio: [], subtitles: [] } },
  markers: { data: mockMarkers },
  "next-episode": { data: { media_file_id: "ep2", title: "Episode 2" } },
};
jest.mock("@tanstack/react-query", () => ({
  useQuery: ({ queryKey }: { queryKey: string[] }) => mockQueries[queryKey[0]] ?? {},
}));
jest.mock("@/api/media", () => ({
  fetchMarkers: jest.fn(),
  fetchMediaStreams: jest.fn(),
  fetchNextEpisode: jest.fn(),
  startStream: () =>
    Promise.resolve({ media_file_id: "ep1", mode: "direct", url: "https://x/ep1", expires_at: "", title: "Episode 1", duration_sec: 1200 }),
}));
jest.mock("@/cast", () => ({
  castStartTime: () => 0,
  castingLabel: () => "",
  CastButton: "CastButton",
  isCasting: () => false,
  localResumePosition: () => 0,
  receiverAbsPosition: () => null,
  shouldRecoverLocally: () => true,
  useCast: () => mockHooks.cast,
  useCastReceiver: () => mockHooks.receiver,
}));
jest.mock("@/download/DownloadProvider", () => ({ useDownloads: () => mockHooks.downloads }));
jest.mock("@/state/auth", () => ({ useApi: () => mockHooks.api }));
jest.mock("@/state/config", () => ({
  deviceName: () => "test",
  get IS_TV() {
    return mockTv.on;
  },
}));
jest.mock("@/state/settings", () => ({
  getSetting: (_k: string, d: unknown) => Promise.resolve(d),
  setSetting: () => Promise.resolve(),
}));
jest.mock("@/state/theme", () => ({
  colors: new Proxy({}, { get: () => "#000" }),
  fonts: new Proxy({}, { get: () => "font" }),
  radius: { sm: 4, md: 8, lg: 8, pill: 999 },
  spacing: { xs: 2, sm: 4, md: 8, lg: 12, xl: 16, xxl: 24 },
  typography: { body: {}, label: {}, caption: {}, heading: {} },
  MIN_TOUCH: 44,
}));
jest.mock("@/ui/Icon", () => ({ Icon: "Icon" }));
jest.mock("@/ui/IconButton", () => ({ IconButton: "IconButton" }));
jest.mock("@/ui/Scrubber", () => ({ Scrubber: "Scrubber" }));
jest.mock("@/room/RoomMemberStrip", () => ({ RoomMemberStrip: "RoomMemberStrip" }));
jest.mock("@/room/useRoomPlayback", () => ({ useRoomPlayback: () => mockRoom }));
jest.mock("@/video/tvPlayerUi", () => ({
  get TVPlayerControls() {
    return mockTv.on ? "TVPlayerControls" : null;
  },
  get TVOptionsPanel() {
    return mockTv.on ? "TVOptionsPanel" : null;
  },
  get TVUpNextCard() {
    return mockTv.on ? "TVUpNextCard" : null;
  },
  get TVPlayerError() {
    return mockTv.on ? "TVPlayerError" : null;
  },
  useTVPlayerBack: () => undefined,
}));

// eslint-disable-next-line @typescript-eslint/no-require-imports
const TestRenderer = require("react-test-renderer");
// eslint-disable-next-line @typescript-eslint/no-require-imports
const { VideoPlayer } = require("../VideoPlayer");
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

type TNode = { type: unknown; props: Record<string, unknown> };
type Root = { root: { findAll(p: (n: TNode) => boolean): TNode[] }; unmount(): void };

beforeAll(() => {
  jest.spyOn(console, "error").mockImplementation(() => undefined);
});
beforeEach(() => {
  jest.spyOn(Date, "now").mockImplementation(() => clock);
});

async function mount(onPlayNext: jest.Mock): Promise<Root> {
  let r: Root | undefined;
  await TestRenderer.act(async () => {
    r = TestRenderer.create(
      React.createElement(VideoPlayer, { mediaFileId: "ep1", onClose: () => undefined, onPlayNext }),
      { createNodeMock: (el: { type: unknown }) => (el.type === "Video" ? { seek: mockSeek } : null) },
    );
  });
  for (let i = 0; i < 5; i += 1) {
    await TestRenderer.act(async () => {
      await Promise.resolve();
    });
  }
  return r as Root;
}

const hosts = (r: Root, type: string): TNode[] => r.root.findAll((n) => n.type === type);
const labels = (r: Root): string[] =>
  r.root.findAll((n) => typeof n.props.accessibilityLabel === "string").map((n) => String(n.props.accessibilityLabel));

/** A fake wall clock: each progress tick lands 2 s after the last, past the TV's post-seek tick guard. */
let clock = 1_700_000_000_000;
async function playhead(r: Root, sec: number): Promise<void> {
  clock += 2000;
  const video = hosts(r, "Video")[0];
  await TestRenderer.act(async () => {
    (video.props.onProgress as (d: object) => void)({ currentTime: sec, playableDuration: sec, seekableDuration: 1200 });
  });
}

/** Every callback the rendered tree exposes that a press, a remote or the picture could fire. */
const HANDLERS = ["onPress", "onSeek", "onPlayNow", "onTogglePause", "onEnd"];
async function pressEverything(r: Root): Promise<void> {
  const fns: (() => void)[] = [];
  for (const n of r.root.findAll((x) => typeof x.type === "string")) {
    for (const h of HANDLERS) {
      const f = n.props[h];
      if (typeof f === "function") fns.push(() => (f as (a?: unknown) => void)(h === "onSeek" ? 1050 : undefined));
    }
    const skip = n.props.skip as { onPress?: () => void } | null | undefined;
    if (skip && typeof skip.onPress === "function") fns.push(skip.onPress);
  }
  for (const f of fns) {
    await TestRenderer.act(async () => {
      f();
    });
  }
}

/** Intro, credits before the countdown, countdown zero, and past it. */
const PLAYHEADS = [20, 1002, 1010, 1015];

/** The fake room hook's answer. `inRoom`: the room plays this file; `bound`: a room is open at all. */
function setRoom(mode: "local" | "room_control" | "room_readonly", bound: boolean, inRoom = mode !== "local"): void {
  mockRoom.mode = mode;
  mockRoom.inRoom = inRoom;
  mockRoom.bound = bound;
}

beforeEach(() => {
  mockSeek.mockClear();
  mockRoom.command = jest.fn();
});

describe.each([
  ["phone", false],
  ["TV", true],
])("VideoPlayer in a Watch Together room (%s)", (_name, tv) => {
  beforeEach(() => {
    mockTv.on = tv;
  });

  it.each([
    ["without control", "room_readonly", true],
    ["with control", "room_control", true],
    ["while the room plays another file (about to follow it)", "room_readonly", false],
  ] as const)("%s: no local advance or local seek is reachable", async (_label, mode, inRoom) => {
    setRoom(mode, true, inRoom);
    const onPlayNext = jest.fn();
    const r = await mount(onPlayNext);
    for (const sec of PLAYHEADS) {
      await playhead(r, sec);
      // No Up Next card and no countdown in a room (A7).
      expect(labels(r).some((l) => l.startsWith("Up Next"))).toBe(false);
      expect(hosts(r, "TVUpNextCard")).toHaveLength(0);
      await pressEverything(r);
    }
    expect(onPlayNext).not.toHaveBeenCalled();
    expect(mockSeek).not.toHaveBeenCalled();
    if (mode !== "room_control") expect(mockRoom.command).not.toHaveBeenCalled();
    r.unmount();
  });

  it("without control: Skip intro and Skip credits are not rendered", async () => {
    setRoom("room_readonly", true);
    const r = await mount(jest.fn());
    for (const sec of [20, 1002]) {
      await playhead(r, sec);
      expect(labels(r).filter((l) => l.startsWith("Skip"))).toEqual([]);
      for (const c of hosts(r, "TVPlayerControls")) expect(c.props.skip).toBeNull();
    }
    r.unmount();
  });

  it("with control: Skip intro is a room seek and Skip credits is the room's next", async () => {
    setRoom("room_control", true);
    const onPlayNext = jest.fn();
    const r = await mount(onPlayNext);
    const skip = async (label: string): Promise<void> => {
      const btn = tv
        ? (hosts(r, "TVPlayerControls")[0].props.skip as { label: string; onPress: () => void })
        : { label, onPress: r.root.findAll((n) => n.props.accessibilityLabel === label && typeof n.props.onPress === "function")[0].props.onPress as () => void };
      expect(btn.label).toBe(label);
      await TestRenderer.act(async () => btn.onPress());
    };
    await playhead(r, 20);
    await skip("Skip intro");
    expect(mockRoom.command).toHaveBeenLastCalledWith("seek", 40);
    await playhead(r, 1002);
    await skip("Skip credits");
    expect(mockRoom.command).toHaveBeenLastCalledWith("next");
    expect(onPlayNext).not.toHaveBeenCalled();
    expect(mockSeek).not.toHaveBeenCalled();
    r.unmount();
  });

  it("outside a room nothing changed: the Up Next card counts down and plays the next episode once", async () => {
    setRoom("local", false);
    const onPlayNext = jest.fn();
    const r = await mount(onPlayNext);
    await playhead(r, 20);
    const intro = tv
      ? (hosts(r, "TVPlayerControls")[0].props.skip as { onPress: () => void }).onPress
      : (r.root.findAll((n) => n.props.accessibilityLabel === "Skip intro" && typeof n.props.onPress === "function")[0].props.onPress as () => void);
    await TestRenderer.act(async () => intro());
    expect(mockSeek).toHaveBeenCalledWith(40);
    await playhead(r, 1002);
    if (tv) expect(hosts(r, "TVUpNextCard")).toHaveLength(1);
    else expect(labels(r).some((l) => l.startsWith("Up Next Episode 2"))).toBe(true);
    await playhead(r, 1010);
    expect(onPlayNext).toHaveBeenCalledTimes(1);
    expect(onPlayNext).toHaveBeenCalledWith("ep2");
    expect(mockRoom.command).not.toHaveBeenCalled();
    r.unmount();
  });
});
