import type { AudioStream, SubtitleStream } from "@/api/types";
import { playerBackLayers, panelSections, panelTitle, preferredRowKey, trackSummary, type PanelState } from "../tvPlayerModel";
import { resolveBack } from "@/tv/backPolicy";

const subs: SubtitleStream[] = [
  { index: 3, language: "en", title: null, forced: false } as SubtitleStream,
  { index: 4, language: "fr", title: "Commentary", forced: true } as SubtitleStream,
];
const audio: AudioStream[] = [
  { index: 1, language: "en", codec: "eac3", channels: 6, default: true } as AudioStream,
  { index: 2, language: "es", codec: "aac", channels: 2 } as AudioStream,
];
const base: PanelState = { subtitles: subs, audio, subtitle: "off", audioIndex: 1, quality: "original", rate: 1 };

describe("subtitle and audio panels (reachable by remote)", () => {
  it("Subtitles lists Off, every track, then burn-in, with the one in force marked", () => {
    const [s] = panelSections("subtitles", base);
    expect(s.rows.map((r) => r.label)).toEqual(["Off", "EN", "FR · Commentary · Forced", "Burn in (image subs)"]);
    expect(s.rows.filter((r) => r.selected).map((r) => r.key)).toEqual(["sub-off"]);
    const [t] = panelSections("subtitles", { ...base, subtitle: 4 });
    expect(t.rows.filter((r) => r.selected).map((r) => r.key)).toEqual(["sub-4"]);
    const [b] = panelSections("subtitles", { ...base, subtitle: "burn" });
    expect(b.rows.filter((r) => r.selected).map((r) => r.key)).toEqual(["sub-burn"]);
  });

  it("each subtitle row applies the choice the stream request takes", () => {
    const [s] = panelSections("subtitles", base);
    expect(s.rows.map((r) => r.pick)).toEqual([
      { type: "subtitle", value: "off" },
      { type: "subtitle", value: 3 },
      { type: "subtitle", value: 4 },
      { type: "subtitle", value: "burn" },
    ]);
  });

  it("Audio lists every track and marks the one in force; with none it says so", () => {
    const [a] = panelSections("audio", base);
    expect(a.rows.map((r) => r.label)).toEqual(["EN · EAC3 · 5.1", "ES · AAC · Stereo"]);
    expect(a.rows.map((r) => r.selected)).toEqual([true, false]);
    expect(a.rows[1].pick).toEqual({ type: "audio", index: 2 });
    const [none] = panelSections("audio", { ...base, audio: [] });
    expect(none.rows).toEqual([]);
    expect(none.empty).toBe("No selectable audio tracks.");
  });

  it("Quality and speed lists both, with each one in force marked", () => {
    const [q, r] = panelSections("options", { ...base, quality: "720p", rate: 1.5 });
    expect(q.title).toBe("Quality");
    expect(q.rows.filter((x) => x.selected).map((x) => x.label)).toEqual(["720p"]);
    expect(r.title).toBe("Speed");
    expect(r.rows.filter((x) => x.selected).map((x) => x.label)).toEqual(["1.5x"]);
  });

  it("a panel opens with the remote on the choice in force, else the first row", () => {
    expect(preferredRowKey(panelSections("subtitles", { ...base, subtitle: 4 }))).toBe("sub-4");
    expect(preferredRowKey(panelSections("audio", { ...base, audioIndex: 2 }))).toBe("aud-2");
    expect(preferredRowKey(panelSections("audio", { ...base, audioIndex: 99 }))).toBe("aud-1");
    expect(preferredRowKey(panelSections("audio", { ...base, audio: [] }))).toBeNull();
  });

  it("titles the panels", () => {
    expect([panelTitle("subtitles"), panelTitle("audio"), panelTitle("options")]).toEqual(["Subtitles", "Audio", "Quality and speed"]);
  });

  it("the track buttons say what is in force without opening them", () => {
    expect(trackSummary(base)).toEqual({ subtitles: "Off", audio: "EN · EAC3 · 5.1", options: "Original · 1x" });
    expect(trackSummary({ ...base, subtitle: 3, audioIndex: 2, quality: "1080p", rate: 1.25 })).toEqual({
      subtitles: "EN",
      audio: "ES · AAC · Stereo",
      options: "1080p · 1.25x",
    });
    expect(trackSummary({ ...base, subtitle: "burn", audioIndex: undefined }).audio).toBe("EN · EAC3 · 5.1");
  });
});

describe("Back in the player closes the controls first, then the player", () => {
  function setup(over: Partial<{ panel: "audio" | null; upNextVisible: boolean; controlsVisible: boolean }> = {}) {
    const log: string[] = [];
    const layers = () =>
      playerBackLayers({
        panel: null,
        upNextVisible: false,
        controlsVisible: true,
        ...over,
        closePanel: () => log.push("closePanel"),
        dismissUpNext: () => log.push("dismissUpNext"),
        hideControls: () => log.push("hideControls"),
        closePlayer: () => log.push("closePlayer"),
      });
    return { log, layers };
  }

  it("controls up: the first Back hides them", () => {
    const { log, layers } = setup();
    expect(resolveBack(layers())).toEqual({ handled: true, layer: "controls" });
    expect(log).toEqual(["hideControls"]);
  });

  it("controls hidden: Back closes the player (and is handled, so the app never exits from here)", () => {
    const { log, layers } = setup({ controlsVisible: false });
    expect(resolveBack(layers())).toEqual({ handled: true, layer: "player" });
    expect(log).toEqual(["closePlayer"]);
  });

  it("a panel open: Back closes the panel and leaves the controls and the player alone", () => {
    const { log, layers } = setup({ panel: "audio" });
    expect(resolveBack(layers()).layer).toBe("panel");
    expect(log).toEqual(["closePanel"]);
  });

  it("the Up Next card is dismissed before the controls hide", () => {
    const { log, layers } = setup({ upNextVisible: true });
    expect(resolveBack(layers()).layer).toBe("up-next");
    expect(log).toEqual(["dismissUpNext"]);
  });

  it("one Back per level: panel, controls, player", () => {
    const state = { panel: "audio" as "audio" | null, controls: true };
    const log: string[] = [];
    const layers = () =>
      playerBackLayers({
        panel: state.panel,
        upNextVisible: false,
        controlsVisible: state.controls,
        closePanel: () => {
          state.panel = null;
          log.push("panel");
        },
        dismissUpNext: () => undefined,
        hideControls: () => {
          state.controls = false;
          log.push("controls");
        },
        closePlayer: () => log.push("player"),
      });
    resolveBack(layers());
    resolveBack(layers());
    resolveBack(layers());
    expect(log).toEqual(["panel", "controls", "player"]);
  });
});
