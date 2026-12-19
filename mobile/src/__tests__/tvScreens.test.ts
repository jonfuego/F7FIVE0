// Remote-control wiring on the screens a TV user reaches after sign-in (tester release item 6).
// Checked on the Android TV emulator by hand (movie detail opens on Play; arrows, Select and the
// media keys work in the player); this reads the sources so a refactor cannot drop the wiring.
import { readFileSync } from "fs";
import { join } from "path";

const mobile = join(__dirname, "..", "..");
const read = (rel: string): string => readFileSync(join(mobile, rel), "utf8").replace(/\s+/g, " ");

describe("movie detail on a TV", () => {
  it("opens with the remote on Play", () => {
    const src = read("app/(tabs)/movies/movie/[id].tsx");
    expect(src).toContain('import { IS_TV } from "@/state/config";');
    expect(src).toMatch(/accessibilityLabel=\{resumeAt \? `Resume from \$\{formatTime\(resumeAt\)\}` : "Play movie"\} \/\/[^}]*hasTVPreferredFocus=\{IS_TV\}/);
  });
});

describe("video player on a TV", () => {
  const src = read("src/video/VideoPlayer.tsx");

  it("listens to the remote through the tested mapping, and only on a TV", () => {
    expect(src).toContain("useTVEventHandler((evt: { eventType?: string }) => { if (!IS_TV || castingRef.current) return;");
    expect(src).toContain("remoteAction(evt?.eventType, controlsVisibleRef.current)");
    for (const a of ["show", "togglePause", "pause", "resume", "forward", "back"]) {
      expect(src).toContain(`case "${a}":`);
    }
  });

  it("puts the remote on Play/Pause when the controls open", () => {
    expect(src).toMatch(/accessibilityLabel=\{paused \? "Play" : "Pause"\} color="#fff" size=\{56\} fill hasTVPreferredFocus=\{IS_TV\}/);
    expect(read("src/ui/IconButton.tsx")).toContain("hasTVPreferredFocus={hasTVPreferredFocus}");
  });
});
