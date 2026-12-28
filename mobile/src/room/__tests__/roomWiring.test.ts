// Range C wiring that lives in screens and the player (source checks, like tvPlayerWiring.test.ts):
// the provider in the root layout, `rooms.enabled` from features, Cast hidden in a room (Q8), the
// player's transport going through the room, the Invites row independent of Requests, the TV header
// count and Home banner, and the Watch together entries beside Play.
import { readFileSync } from "fs";
import { join } from "path";

jest.mock("react-native", () => ({ AppState: { addEventListener: () => ({ remove: () => undefined }) } }));
jest.mock("@/state/auth", () => ({ useApi: () => null, useAuth: () => ({ status: "signedOut" }) }));
jest.mock("@tanstack/react-query", () => ({ useQuery: () => ({}) }));

// eslint-disable-next-line @typescript-eslint/no-require-imports
const { roomsEnabled } = require("../RoomProvider");

const read = (rel: string): string => readFileSync(join(__dirname, "..", "..", "..", rel), "utf8").replace(/\s+/g, " ");

describe("rooms.enabled from /api/client/features", () => {
  it("on only when the server says so (an older server without the key: off)", () => {
    expect(roomsEnabled({ rooms: { enabled: true } })).toBe(true);
    expect(roomsEnabled({ rooms: { enabled: false } })).toBe(false);
    expect(roomsEnabled({})).toBe(false);
    expect(roomsEnabled(undefined)).toBe(false);
  });
});

describe("wiring", () => {
  it("RoomProvider wraps the app in the root layout, with the phone invite banner", () => {
    const src = read("app/_layout.tsx");
    expect(src).toContain("<RoomProvider>");
    expect(src).toContain("</RoomProvider>");
    expect(src).toContain("IS_TV ? null : <RoomInviteBanner />");
  });

  it("the player hides Cast in a room and routes its transport through the room", () => {
    const src = read("src/video/VideoPlayer.tsx");
    expect(src).toContain("{inRoom ? null : <CastButton");
    expect(src).toContain("useRoomPlayback(");
    expect(src).toMatch(/onTogglePause=\{room\.mode === "room_readonly" \? null : \(\) => \{ userTogglePause\(\);/);
    expect(src).toContain("room: inRoomRef.current ? { hasControl:");
    expect(src).toContain('room.mode === "room_readonly" ? null');
    expect(src).toContain("<RoomMemberStrip");
  });

  it("Account: the Invites row is gated on rooms only, not on Requests", () => {
    const src = read("app/(tabs)/account/index.tsx");
    expect(src).toContain("{room.enabled ? ( <InvitesRow count={room.view.invites.length}");
    expect(src).not.toMatch(/requestsOn[^}]*InvitesRow/);
  });

  it("TV: header invite count and the Home banner", () => {
    expect(read("src/tv/TVNavBar.tsx")).toContain("inviteCount(room.view.invites.length)");
    expect(read("app-tv/browse.tv.tsx")).toContain("<TVRoomInviteBanner />");
    expect(read("src/room/TVRoomInviteBanner.tsx")).toContain("<TVInviteBanner");
  });

  it("Watch together beside Play on the movie page and on episode rows", () => {
    expect(read("app/(tabs)/movies/movie/[id].tsx")).toContain("<WatchTogetherButton mediaFileId={fileId} />");
    expect(read("app/(tabs)/movies/season/[id]/[season].tsx")).toContain("<WatchTogetherButton mediaFileId={fileId} compact />");
  });
});
