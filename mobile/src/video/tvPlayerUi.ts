// Phone stub for the TV player's UI. Metro resolves tvPlayerUi.tv.tsx instead of this file when
// EXPO_TV=1 (see metro.config.js), so the phone bundle carries none of the TV controls and the phone's
// player keeps the overlay it has always had. Same pattern as CastButton.tv.tsx.
import type { ComponentType } from "react";

import type { BackLayer } from "@/tv/backPolicy";
import type { TVControlsProps, TVPanelProps, TVPlayerErrorProps, TVUpNextProps } from "./tvPlayerTypes";

export const TVPlayerControls: ComponentType<TVControlsProps> | null = null;
export const TVOptionsPanel: ComponentType<TVPanelProps> | null = null;
export const TVUpNextCard: ComponentType<TVUpNextProps> | null = null;
export const TVPlayerError: ComponentType<TVPlayerErrorProps> | null = null;

/** The phone leaves the Back button to the navigator. */
export function useTVPlayerBack(_layers: BackLayer[]): void {
  // no-op
}
