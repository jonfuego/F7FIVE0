// 10-foot layout rules, pure so jest covers them. A Chromecast with Google TV draws its 1080p UI at
// about 1440 x 810 dp (density 1.33), so a phone screen laid out in dp for 360 dp reads tiny and sits
// hard against edges that many TVs crop. Everything here is in dp.
import { TV_MIN } from "./sizes";

/** Keep content this far from every edge: about 5% of the screen, never less than 48 dp. Overscan on a
 * TV crops the outer few percent, and a row that starts on the edge looks cut off. */
export const OVERSCAN_MIN_DP = 48;
export const OVERSCAN_FRACTION = 0.05;

export interface Insets {
  h: number;
  v: number;
}

export function overscanInsets(width: number, height: number): Insets {
  return {
    h: Math.max(OVERSCAN_MIN_DP, Math.round(width * OVERSCAN_FRACTION)),
    v: Math.max(OVERSCAN_MIN_DP, Math.round(height * OVERSCAN_FRACTION)),
  };
}

/** The type scale, in sp. Nothing the viewer has to read is smaller than `caption`; body text and
 * labels are 24; headings and titles are larger. */
export const TV_TYPE = {
  caption: 22,
  body: 24,
  label: 24,
  heading: 32,
  title: 44,
  display: 56,
} as const;

/** No font on a TV screen goes below this. */
export const TV_MIN_FONT_SP = TV_TYPE.caption;
/** Body copy and labels go no lower than this. */
export const TV_MIN_BODY_SP = TV_TYPE.body;

export const TV_GRID_GAP = 24;

/** Poster columns that fit between the overscan margins, at least `TV_MIN.poster` wide each. */
export function tvGridColumns(width: number, insets: Insets): number {
  const usable = width - insets.h * 2;
  const cell = TV_MIN.poster + 8 + TV_GRID_GAP;
  return Math.max(3, Math.floor((usable + TV_GRID_GAP) / cell));
}

/** Width of one poster in a grid of `columns`, filling the usable width exactly. */
export function tvGridItemWidth(width: number, insets: Insets, columns: number): number {
  const usable = width - insets.h * 2;
  return Math.floor((usable - TV_GRID_GAP * (columns - 1)) / columns) - 8;
}

/** The widest a form (sign-in) or reading column (an overview) grows before it stops looking stretched. */
export const TV_FORM_MAX_WIDTH = 760;
export const TV_READING_MAX_WIDTH = 920;

export function clampWidth(available: number, max: number): number {
  return Math.min(available, max);
}
