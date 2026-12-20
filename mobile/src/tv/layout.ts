// 10-foot layout rules, pure so jest covers them. The numbers live in ./tvTheme (a 960 x 540 dp canvas:
// a Chromecast with Google TV draws 1920 x 1080 px at density 320); this file turns them into margins
// and grid geometry for whatever window the app is given. Everything here is in dp.
import {
  TV_GRID_GAP,
  TV_MAX_FONT_SP,
  TV_MIN_BODY_SP,
  TV_MIN_FONT_SP,
  TV_OVERSCAN,
  TV_OVERSCAN_FRACTION,
  TV_POSTER,
  TV_RING_STYLE,
  TV_TYPE,
  TV_WIDTH,
} from "./tvTheme";

export { TV_GRID_GAP, TV_MAX_FONT_SP, TV_MIN_BODY_SP, TV_MIN_FONT_SP, TV_TYPE };

export interface Insets {
  h: number;
  v: number;
}

/** Keep content this far from every edge: 5% of the window, never less than the canvas's 48 dp left
 * and right and 27 dp top and bottom. Overscan on a TV crops the outer few percent, and a row that
 * starts on the edge looks cut off. */
export function overscanInsets(width: number, height: number): Insets {
  return {
    h: Math.max(TV_OVERSCAN.h, Math.round(width * TV_OVERSCAN_FRACTION)),
    v: Math.max(TV_OVERSCAN.v, Math.round(height * TV_OVERSCAN_FRACTION)),
  };
}

/** Poster columns that fit between the overscan margins, at least `TV_POSTER.gridMin` wide each. */
export function tvGridColumns(width: number, insets: Insets): number {
  const usable = width - insets.h * 2;
  const cell = TV_POSTER.gridMin + TV_RING_STYLE.room + TV_GRID_GAP;
  return Math.max(3, Math.floor((usable + TV_GRID_GAP) / cell));
}

/** Width of one poster in a grid of `columns`, filling the usable width exactly. */
export function tvGridItemWidth(width: number, insets: Insets, columns: number): number {
  const usable = width - insets.h * 2;
  return Math.floor((usable - TV_GRID_GAP * (columns - 1)) / columns) - TV_RING_STYLE.room;
}

/** The widest a form (sign-in) or reading column (an overview) grows before it stops looking stretched. */
export const TV_FORM_MAX_WIDTH = TV_WIDTH.form;
export const TV_READING_MAX_WIDTH = TV_WIDTH.reading;

export function clampWidth(available: number, max: number): number {
  return Math.min(available, max);
}
