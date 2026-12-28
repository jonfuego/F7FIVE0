// Props of the TV player's pieces. Types only, so the phone's stub (tvPlayerUi.ts) and the TV file
// (tvPlayerUi.tv.tsx) agree without the phone bundle importing any TV component.
import type { PanelPick, PanelSection, TvPanel } from "./tvPlayerModel";

export interface TVControlsProps {
  title: string;
  paused: boolean;
  position: number;
  duration: number;
  /** What each track button currently says (the choice in force). */
  summary: { subtitles: string; audio: string; options: string };
  /** A Skip intro / Skip credits button while one of those markers is active. */
  skip: { label: string; onPress: () => void } | null;
  /** The button that opened the last panel, which takes focus back when the panel closes. */
  returnFocusTo: TvPanel | null;
  /** Null in a Watch Together room without control: the Play/Pause button is not rendered. */
  onTogglePause: (() => void) | null;
  onOpenPanel: (panel: TvPanel) => void;
  /** True while the remote is on the play button (the seek row), false when it leaves. */
  onSeekZoneChange: (inZone: boolean) => void;
  /** Any focus movement: keeps the controls up a little longer. */
  onActivity: () => void;
}

export interface TVPanelProps {
  title: string;
  sections: PanelSection[];
  preferredKey: string | null;
  onPick: (pick: PanelPick) => void;
}

export interface TVUpNextProps {
  title: string;
  secondsLeft: number;
  onPlayNow: () => void;
  onCancel: () => void;
}

export interface TVPlayerErrorProps {
  message: string;
  onRetry: () => void;
  onClose: () => void;
}
