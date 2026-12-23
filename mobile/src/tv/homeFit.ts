// Do the posters fit? Pure height estimates for the poster grid and the Home rows on the 960 x 540 dp
// screen, from the theme's numbers, so jest can check them. Text lines are estimated at 1.3 x the font
// size, which runs tall, so a pass here is a pass on the device. In Jon's couch test about 3.5 posters
// fit across and the bottom row was cut off.
import { overscanInsets } from "./layout";
import { TV_CANVAS, TV_CONTROL, TV_HEIGHT, TV_POSTER, TV_RING_STYLE, TV_TYPE } from "./tvTheme";

const lineHeight = (sp: number): number => Math.ceil(sp * 1.3);

/** spacing.xs: the gap under a poster before its title, and under a rail title. */
const GAP_XS = 4;
/** spacing.sm: card bottom margin, a rail row's top and bottom padding, and the nav bar's bottom padding. */
const GAP_SM = 8;
/** spacing.md: the margin under a rail. */
const GAP_MD = 12;

/** A titled poster in a grid or a row: the poster, its ring room, a one-line title and a one-line meta. */
export function posterCardHeight(posterWidth: number): number {
  return (
    Math.round(posterWidth * 1.5) + TV_RING_STYLE.room + GAP_XS + lineHeight(TV_TYPE.body) + lineHeight(TV_TYPE.caption) + GAP_SM
  );
}

/** One Home rail: its title, then a row of titled posters with room for the ring above and below. */
export function railHeight(posterWidth: number = TV_POSTER.row): number {
  return lineHeight(TV_TYPE.heading) + GAP_XS + GAP_SM * 2 + posterCardHeight(posterWidth) + GAP_MD;
}

/** The nav bar's height: the top margin, the pill and its bottom padding. */
export function navBarHeight(height: number): number {
  return overscanInsets(TV_CANVAS.width, height).v + TV_CONTROL.nav + GAP_SM;
}

/** The height left for a screen under the nav bar: the tab scene pads its bottom by half the margin. */
export function sceneHeight(width: number = TV_CANVAS.width, height: number = TV_CANVAS.height): number {
  const insets = overscanInsets(width, height);
  return height - navBarHeight(height) - Math.round(insets.v / 2);
}

/** The single control row above a grid: a chip and the row's padding. */
export function controlRowHeight(): number {
  return TV_CONTROL.chip + GAP_SM;
}

/** Home: the details panel on top, then rails. */
export function homeFirstRailBottom(posterWidth: number = TV_POSTER.row): number {
  return TV_HEIGHT.infoPanel + railHeight(posterWidth);
}

/** How many poster rows a grid shows under the control row (fractional). */
export function gridRowsVisible(posterWidth: number): number {
  return (sceneHeight() - controlRowHeight()) / posterCardHeight(posterWidth);
}
