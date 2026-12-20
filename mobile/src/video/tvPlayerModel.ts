// The TV player's options panel and Back rules as pure data, so jest covers them without a device.
import type { AudioStream, StreamQuality, SubtitleChoice, SubtitleStream } from "@/api/types";
import type { BackLayer } from "@/tv/backPolicy";
import { audioLabel, defaultAudioIndex, QUALITIES, qualityLabel, subtitleLabel } from "./streamChoices";

export type TvPanel = "subtitles" | "audio" | "options";

export const TV_SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 2] as const;

export type PanelPick =
  | { type: "subtitle"; value: SubtitleChoice }
  | { type: "audio"; index: number }
  | { type: "quality"; value: StreamQuality }
  | { type: "speed"; value: number };

export interface PanelRow {
  key: string;
  label: string;
  selected: boolean;
  pick: PanelPick;
}

export interface PanelSection {
  title: string | null;
  rows: PanelRow[];
  /** Said when the section has no rows ("No selectable audio tracks."). */
  empty?: string;
}

export interface PanelState {
  subtitles: SubtitleStream[];
  audio: AudioStream[];
  subtitle: SubtitleChoice;
  /** The audio index in force (the user's pick, else the container default). */
  audioIndex: number | undefined;
  quality: StreamQuality;
  rate: number;
}

export function panelTitle(panel: TvPanel): string {
  return panel === "subtitles" ? "Subtitles" : panel === "audio" ? "Audio" : "Quality and speed";
}

/** The rows an options panel lists. Each carries the pick it applies, so the panel is one list whatever
 * it holds: Subtitles is Off, each track, then burn-in; Audio is each track; Options is quality, speed. */
export function panelSections(panel: TvPanel, s: PanelState): PanelSection[] {
  if (panel === "subtitles") {
    const rows: PanelRow[] = [
      { key: "sub-off", label: "Off", selected: s.subtitle === "off", pick: { type: "subtitle", value: "off" } },
      ...s.subtitles.map((t) => ({
        key: `sub-${t.index}`,
        label: subtitleLabel(t),
        selected: s.subtitle === t.index,
        pick: { type: "subtitle", value: t.index } as PanelPick,
      })),
      { key: "sub-burn", label: "Burn in (image subs)", selected: s.subtitle === "burn", pick: { type: "subtitle", value: "burn" } },
    ];
    return [{ title: null, rows }];
  }
  if (panel === "audio") {
    return [
      {
        title: null,
        rows: s.audio.map((a) => ({
          key: `aud-${a.index}`,
          label: audioLabel(a),
          selected: s.audioIndex === a.index,
          pick: { type: "audio", index: a.index } as PanelPick,
        })),
        empty: "No selectable audio tracks.",
      },
    ];
  }
  return [
    {
      title: "Quality",
      rows: QUALITIES.map((q) => ({
        key: `q-${q}`,
        label: qualityLabel(q),
        selected: s.quality === q,
        pick: { type: "quality", value: q } as PanelPick,
      })),
    },
    {
      title: "Speed",
      rows: TV_SPEEDS.map((r) => ({
        key: `r-${r}`,
        label: `${r}x`,
        selected: s.rate === r,
        pick: { type: "speed", value: r } as PanelPick,
      })),
    },
  ];
}

/** The row that takes the remote's focus when a panel opens: the one in force, else the first. */
export function preferredRowKey(sections: PanelSection[]): string | null {
  const all = sections.flatMap((s) => s.rows);
  return (all.find((r) => r.selected) ?? all[0])?.key ?? null;
}

/** What the track buttons under the seek bar say (the choice in force), so a viewer sees it without opening them. */
export function trackSummary(s: PanelState): { subtitles: string; audio: string; options: string } {
  const sub =
    s.subtitle === "off"
      ? "Off"
      : s.subtitle === "burn"
        ? "Burned in"
        : subtitleLabel(s.subtitles.find((t) => t.index === s.subtitle) ?? { index: s.subtitle } as SubtitleStream);
  const idx = s.audioIndex ?? defaultAudioIndex(s.audio);
  const a = s.audio.find((x) => x.index === idx);
  return {
    subtitles: sub,
    audio: a ? audioLabel(a) : "Default",
    options: `${qualityLabel(s.quality)} · ${s.rate}x`,
  };
}

export interface PlayerBackState {
  panel: TvPanel | null;
  upNextVisible: boolean;
  controlsVisible: boolean;
  closePanel: () => void;
  dismissUpNext: () => void;
  hideControls: () => void;
  closePlayer: () => void;
}

/** Back in the player, innermost first: close the options panel, dismiss the Up Next card, hide the
 * controls, then leave the player. The last layer is always open, so Back from the player never falls
 * through to the app. */
export function playerBackLayers(s: PlayerBackState): BackLayer[] {
  return [
    { name: "panel", active: s.panel !== null, close: s.closePanel },
    { name: "up-next", active: s.upNextVisible, close: s.dismissUpNext },
    { name: "controls", active: s.controlsVisible, close: s.hideControls },
    { name: "player", active: true, close: s.closePlayer },
  ];
}
