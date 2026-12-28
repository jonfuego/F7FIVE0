// Wiring that has no render test of its own: the music layer is mounted once in the root layout, the three
// invite-accept paths do not navigate into a /watch screen for a music room, and an album offers
// "Listen together" with its track files.
import { readFileSync } from "fs";
import { join } from "path";

const root = join(__dirname, "..", "..", "..");
const read = (p: string) => readFileSync(join(root, p), "utf8");

describe("music room wiring", () => {
  it("the root layout mounts the music layer", () => {
    expect(read("app/_layout.tsx")).toContain("<RoomMusicLayer />");
  });

  it("every accept path goes through roomWatchPath, never straight to /watch", () => {
    for (const f of ["src/room/RoomInviteBanner.tsx", "src/room/TVRoomInviteBanner.tsx", "app/(tabs)/account/invites.tsx"]) {
      const s = read(f);
      expect(s).toContain("roomWatchPath(snap)");
      expect(s).not.toContain("`/watch/${snap.state.media_file_id}`");
    }
  });

  it("an album offers Listen together with its track files", () => {
    const s = read("src/screens/AlbumDetailScreen.tsx");
    expect(s).toContain("<WatchTogetherButton");
    expect(s).toContain("mediaFileIds=");
    expect(read("src/room/WatchTogetherButton.tsx")).toContain("LABELS.listenTogether");
  });

  it("the layer drives react-native-track-player only through the engine's interface, and a TV has no player", () => {
    const s = read("src/room/RoomMusicLayer.tsx");
    expect(s).toContain("hasPlayer: !IS_TV");
    expect(s).toContain("engine.appState(next)");
  });
});
