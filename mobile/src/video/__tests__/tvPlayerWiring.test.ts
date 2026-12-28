// Wiring of the TV player (the sources are read, since jest runs in Node without a device): the remote
// handler, Back, the controls and the options panels are all attached, TV-only, and the phone's player
// keeps what it had.
import { readFileSync } from "fs";
import { join } from "path";

const mobile = join(__dirname, "..", "..", "..");
const read = (rel: string): string => readFileSync(join(mobile, rel), "utf8");
const flat = (rel: string): string => read(rel).replace(/\s+/g, " ");

describe("the player on a TV", () => {
  const src = flat("src/video/VideoPlayer.tsx");

  it("Back closes the panel, the Up Next card, the controls, then the player", () => {
    expect(src).toContain("useTVPlayerBack( playerBackLayers({");
    expect(src).toContain("closePanel: closeTvPanel,");
    expect(src).toContain("hideControls: () => setControlsVisible(false),");
    // The player layer is the screen's own close: it invalidates watch state and goes back one screen.
    expect(src).toContain("closePlayer: onClose,");
    expect(flat("app-tv/playback.tv.tsx")).toContain("onClose={() => { invalidateWatchState(); router.back(); }}");
  });

  it("the controls, panels, Up Next card and error screen come from the TV module only", () => {
    expect(src).toContain("{controlsVisible && IS_TV && TVPlayerControls ? (");
    expect(src).toContain("{IS_TV && TVOptionsPanel && tvPanel ? (");
    expect(src).toContain("{IS_TV && TVUpNextCard && upNextVisible && next ? (");
    expect(src).toContain("if (IS_TV && TVPlayerError) {");
  });

  it("the phone keeps its overlay, its Skip buttons and its Up Next card", () => {
    expect(src).toContain(") : controlsVisible ? ( <View style={styles.overlay} pointerEvents=\"box-none\">");
    // One Skip button for both markers, its label and action from roomPlayerGate.skipButton.
    expect(src).toContain("{!IS_TV && skip ? (");
    expect(src).toContain("accessibilityLabel={skip.label}");
    expect(src).toContain("{!IS_TV && upNextVisible && next ? (");
    expect(src).toContain("<Modal visible={pickerOpen}");
  });

  it("the picture is not a focus stop on a TV, so Select never double-toggles", () => {
    expect(src).toContain("focusable={IS_TV ? false : undefined}");
  });

  it("subtitles, audio and quality / speed each have a button that opens a panel", () => {
    const ui = flat("src/video/tvPlayerUi.tv.tsx");
    expect(ui).toContain('panel="subtitles"');
    expect(ui).toContain('panel="audio"');
    expect(ui).toContain('panel="options"');
    expect(ui).toContain('trap={["up", "down", "left", "right"]}');
    expect(ui).toContain("hasTVPreferredFocus={r.key === preferredKey}");
    expect(ui).toContain("hasTVPreferredFocus={returnFocusTo === panel}");
  });

  it("resume and continue-watching still start where they left off", () => {
    expect(src).toContain("const positionRef = useRef(resumeSec);");
    expect(src).toContain("const requestedResume = useRef(resumeSec);");
    const watch = flat("app-tv/playback.tv.tsx");
    expect(watch).toContain("const resumeSec = explicit ?? resumePointFor(progress.data);");
    expect(watch).toContain("resumeSec={resumeSec}");
    expect(watch).toContain("onPlayNext={(nextId) => router.replace(`/watch/${nextId}?auto=1`)}");
    // Progress is still reported every 15 s and keyed by the media file.
    expect(src).toContain("const PROGRESS_INTERVAL_SEC = 15;");
    expect(src).toContain("`/api/progress/${mediaFileId}`");
  });

  it("a remote seek is not undone by the stale progress tick that follows it", () => {
    expect(src).toContain("if (IS_TV && Date.now() - lastSeekAt.current < 1500) return;");
  });
});

describe("the phone's player stub", () => {
  const stub = read("src/video/tvPlayerUi.ts");

  it("exports no TV component and no Back handler", () => {
    expect(stub).toContain("export const TVPlayerControls: ComponentType<TVControlsProps> | null = null;");
    expect(stub).toContain("export const TVOptionsPanel: ComponentType<TVPanelProps> | null = null;");
    expect(stub).toContain("export const TVUpNextCard: ComponentType<TVUpNextProps> | null = null;");
    expect(stub).toContain("export const TVPlayerError: ComponentType<TVPlayerErrorProps> | null = null;");
    expect(stub).not.toMatch(/from "@\/tv\/(?!backPolicy)/);
    expect(stub).not.toContain("useTVBack");
  });

  it("the phone's player imports nothing from the TV kit", () => {
    expect(read("src/video/VideoPlayer.tsx")).not.toMatch(/from "@\/tv\//);
  });
});
