// Every number the TV layout uses, in one place, in dp.
//
// The canvas is 960 x 540 dp. A Chromecast with Google TV draws 1920 x 1080 px at density 320 (adb
// `wm size` / `wm density`), so its window is 960 x 540 dp, and Android TV / Google TV guidance is
// written in dp for that canvas: about 48 dp of overscan margin left and right, 27 dp top and bottom,
// 14 to 16 sp body text, 24 to 32 sp titles. An earlier pass sized things as if 1 dp were 1 px (24 sp
// body, 48 dp margins on a 1920 canvas) and everything came out about twice too big on the device.
// Do not put a bare number in a TV screen: add it here, so the 960 x 540 test sees it.

/** The window a 1080p Google TV reports to the app, in dp. */
export const TV_CANVAS = { width: 960, height: 540 } as const;

/** Overscan margins of the canvas (5% each way): content stays this far from the edges. */
export const TV_OVERSCAN = { h: 48, v: 27 } as const;
/** On a window larger or smaller than the canvas the margins stay 5% of it, never less than TV_OVERSCAN. */
export const TV_OVERSCAN_FRACTION = 0.05;

/** The type scale, in sp. Nothing the viewer has to read is smaller than `caption`. */
export const TV_TYPE = {
  /** Meta lines, small labels, captions. */
  caption: 12,
  /** Body copy, tile titles, list rows. */
  body: 14,
  label: 14,
  /** Top navigation. */
  nav: 16,
  /** Button text, episode titles, track names. */
  button: 16,
  /** Row titles, facts lines. */
  heading: 20,
  /** Screen titles, the info panel's title. */
  title: 28,
  /** Detail-screen titles. The largest type on a TV screen. */
  display: 32,
} as const;

/** No font on a TV screen goes below this, or above TV_MAX_FONT_SP. */
export const TV_MIN_FONT_SP = TV_TYPE.caption;
export const TV_MAX_FONT_SP = TV_TYPE.display;
/** Body copy and labels go no lower than this. */
export const TV_MIN_BODY_SP = TV_TYPE.body;

/** The focus look every focusable thing shares: a small scale-up and a 3 dp ring. */
export const TV_RING_STYLE = {
  scale: 1.06,
  width: 3,
  /** Room a poster leaves for its own ring, left and right together. */
  room: 6,
} as const;

/** Gap between grid cells and between cards in a row. */
export const TV_GRID_GAP = 12;

/** Controls. Heights are what the remote lands on; all of them are at least TV_CONTROL.chip. */
export const TV_CONTROL = {
  /** A filter chip or a sort chip. */
  chip: 32,
  /** The top navigation pill. */
  nav: 36,
  navIcon: 18,
  /** The wordmark's height in the nav bar (its plate adds a quarter on each side). */
  logo: 16,
  /** The wordmark on the sign-in screen. */
  logoLarge: 28,
  /** A text field on the sign-in screen. */
  field: 44,
  /** A button with a label (Play, Resume, Filter & sort). */
  button: 40,
  /** An icon-only button. */
  icon: 40,
  iconGlyph: 20,
  /** A row in a list: a track, an episode line, a panel option. */
  row: 44,
  /** Cover art beside a row. */
  rowArt: 40,
  /** The watched check on a poster. */
  badge: 20,
  /** The play disc on a Continue Watching card. */
  playDisc: 36,
} as const;

/** Poster, tile and card sizes. Posters are portrait 2:3, tiles square, wide cards 16:9. */
export const TV_POSTER = {
  /** The smallest a grid poster gets; seven fit across 864 dp (960 minus both margins). */
  gridMin: 104,
  /** A poster in a Home row. */
  row: 112,
  /** A square tile in a Home row or a search result. */
  tile: 112,
  /** A 16:9 Continue Watching card. */
  wide: 200,
} as const;

/** Fixed widths that belong to one screen. Every one fits inside the canvas minus both margins. */
export const TV_WIDTH = {
  /** The Filter & sort side panel. */
  filterPanel: 320,
  /** The player's options panel. */
  playerPanel: 340,
  /** The player's Up Next card. */
  upNext: 320,
  /** A value under a track button in the player. */
  trackValue: 140,
  /** The Retry / Refresh button on an error or empty screen. */
  retryButton: 120,
  /** The sign-in column. */
  form: 480,
  /** A paragraph of overview text. */
  reading: 560,
  /** The poster beside a detail screen's title. */
  detailPoster: 140,
  /** Album art on the album screen. */
  albumArt: 160,
  /** The type selector's cap, so a long label never pushes the Filter & sort button off the row. */
  typeSelector: 640,
} as const;

/** Heights that belong to one screen. */
export const TV_HEIGHT = {
  /** The details panel above the Home rows. */
  infoPanel: 112,
  /** The key art behind a detail screen. */
  backdrop: 220,
  /** The player's play button. */
  playButton: 72,
} as const;
