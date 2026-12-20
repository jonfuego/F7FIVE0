// Posters on a 960 x 540 dp TV: seven across in a grid, about two rows visible under the one control row,
// a Home rail (title plus row of posters) fully visible under the details panel, and the shared cards
// built from the theme. Jon's couch test showed about 3.5 posters per row, cut off at the bottom.
import { readFileSync } from "fs";
import { join } from "path";

import { gridColumns, gridItemWidth } from "../gridGeometry";
import { controlRowHeight, gridRowsVisible, homeFirstRailBottom, posterCardHeight, railHeight, sceneHeight } from "../homeFit";
import { TV_CONTROL, TV_HEIGHT, TV_POSTER, TV_RING_STYLE, TV_TYPE } from "../tvTheme";

const mobile = join(__dirname, "..", "..", "..");
const flat = (rel: string): string => readFileSync(join(mobile, rel), "utf8").replace(/\s+/g, " ");

describe("grid posters", () => {
  it("seven portrait posters across, each 104 dp or wider", () => {
    const cols = gridColumns(960, 540);
    expect(cols).toBeGreaterThanOrEqual(6);
    expect(cols).toBeLessThanOrEqual(7);
    expect(gridItemWidth(960, cols)).toBeGreaterThanOrEqual(TV_POSTER.gridMin);
  });

  it("about two rows are visible under the single control row", () => {
    const w = gridItemWidth(960, gridColumns(960, 540));
    const rows = gridRowsVisible(w);
    expect(rows).toBeGreaterThanOrEqual(1.9);
    expect(rows).toBeLessThanOrEqual(2.4);
  });

  it("the scene under the nav bar is tall enough for the control row and one whole poster row", () => {
    const w = gridItemWidth(960, gridColumns(960, 540));
    expect(controlRowHeight() + posterCardHeight(w)).toBeLessThanOrEqual(sceneHeight());
  });
});

describe("Home rows", () => {
  it("the details panel and the first rail, title and posters, are fully on screen", () => {
    expect(homeFirstRailBottom()).toBeLessThanOrEqual(sceneHeight());
  });

  it("the second rail's title shows under the first, so a second row is visible", () => {
    const secondTitle = Math.ceil(TV_TYPE.heading * 1.3) + 4;
    expect(homeFirstRailBottom() + secondTitle).toBeLessThanOrEqual(sceneHeight());
  });

  it("a Continue Watching rail (16:9 cards) is no taller than a poster rail", () => {
    const wideCard = Math.round((TV_POSTER.wide * 9) / 16) + TV_RING_STYLE.room + 4 + Math.ceil(TV_TYPE.body * 1.3) + Math.ceil(TV_TYPE.caption * 1.3) + 8;
    expect(wideCard).toBeLessThanOrEqual(posterCardHeight(TV_POSTER.row));
  });

  it("the details panel fits its title, meta line and two lines of overview", () => {
    const need = Math.ceil(TV_TYPE.title * 1.3) + Math.ceil(TV_TYPE.nav * 1.3) + 2 * Math.ceil(TV_TYPE.body * 1.3) + 4 * 2 + 8;
    expect(TV_HEIGHT.infoPanel).toBeGreaterThanOrEqual(need);
    expect(railHeight()).toBeGreaterThan(posterCardHeight(TV_POSTER.row));
  });

  it("the Home cards take their sizes from the theme", () => {
    const src = flat("app-tv/browse.tv.tsx");
    expect(src).toContain("width={TV_POSTER.wide}");
    expect(src).toContain("size={TV_POSTER.tile}");
    expect(src).toContain("width={TV_POSTER.row}");
    expect(src).toContain("fontSize: TV_TYPE.heading");
    expect(src).toContain("gap: TV_GRID_GAP");
    expect(flat("src/tv/TVInfoPanel.tsx")).toContain("INFO_PANEL_HEIGHT = TV_HEIGHT.infoPanel");
  });
});

describe("the shared poster cards", () => {
  it("keep room for the ring from the theme, not a bare 8", () => {
    for (const f of ["src/ui/PosterCard.tv.tsx", "src/ui/ContinueWatchingCard.tv.tsx"]) {
      const src = flat(f);
      expect(src).toContain("width + TV_RING_STYLE.room");
      expect(src).not.toMatch(/width \+ 8/);
    }
  });

  it("set title and meta in body and caption sizes, and sit close under the poster", () => {
    for (const f of ["src/ui/PosterCard.tv.tsx", "src/ui/Tile.tv.tsx", "src/ui/ContinueWatchingCard.tv.tsx"]) {
      const src = flat(f);
      expect(src).toContain("fontSize: TV_TYPE.body");
      expect(src).toContain("fontSize: TV_TYPE.caption");
      expect(src).toContain("marginBottom: spacing.sm");
    }
  });

  it("the Collections screen uses the same grid as the library (columns and width from the layout), not five", () => {
    const src = flat("src/screens/CollectionsScreen.tv.tsx");
    expect(src).toContain("useTVLayout()");
    expect(src).not.toContain("const COLUMNS = 5");
    expect(src).not.toContain("numColumns={COLUMNS}");
    expect(src).toContain("numColumns={columns}");
  });

  it("the card heights the fit test uses are what the 7-across grid draws", () => {
    const w = gridItemWidth(960, 7);
    expect(Math.round(w * 1.5)).toBeGreaterThan(TV_CONTROL.chip * 4);
    expect(posterCardHeight(w)).toBeLessThan(sceneHeight() / 1.9);
  });
});
