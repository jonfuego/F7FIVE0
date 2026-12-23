// The TV theme, checked against the window a 1080p Chromecast with Google TV gives the app: 1920 x 1080
// px at density 320 is 960 x 540 dp. The first TV pass laid everything out as if 1 dp were 1 px, so
// body text was 24 sp and margins 48 dp on a canvas half that size, and the screen came out 2x too big.
import { overscanInsets, tvGridColumns, tvGridItemWidth, TV_MIN_BODY_SP, TV_MIN_FONT_SP } from "../layout";
import { TV_CANVAS, TV_CONTROL, TV_GRID_GAP, TV_MAX_FONT_SP, TV_OVERSCAN, TV_POSTER, TV_RING_STYLE, TV_TYPE } from "../tvTheme";
import { gridColumns, gridItemWidth } from "../gridGeometry";
import { useTVLayout } from "../useTVLayout";

let mockWindow = { width: 960, height: 540 };
jest.mock("react-native", () => ({
  useWindowDimensions: () => mockWindow,
  Platform: { isTV: true, OS: "android" },
}));

describe("the 960 x 540 dp canvas", () => {
  it("is what 1920 x 1080 px at density 320 comes to", () => {
    expect(TV_CANVAS).toEqual({ width: 1920 / (320 / 160), height: 1080 / (320 / 160) });
  });

  it("overscan is about 48 dp left and right and 27 dp top and bottom", () => {
    expect(TV_OVERSCAN).toEqual({ h: 48, v: 27 });
    expect(overscanInsets(960, 540)).toEqual({ h: 48, v: 27 });
    // Both are 5% of the canvas.
    expect(TV_OVERSCAN.h / TV_CANVAS.width).toBeCloseTo(0.05, 5);
    expect(TV_OVERSCAN.v / TV_CANVAS.height).toBeCloseTo(0.05, 5);
  });

  it("a bigger window keeps 5% margins, never less than the canvas's", () => {
    expect(overscanInsets(1920, 1080)).toEqual({ h: 96, v: 54 });
    expect(overscanInsets(640, 360)).toEqual({ h: 48, v: 27 });
  });
});

describe("type scale (sp)", () => {
  it("body is 14 to 16, navigation 16, titles 24 to 32", () => {
    expect(TV_TYPE.body).toBeGreaterThanOrEqual(14);
    expect(TV_TYPE.body).toBeLessThanOrEqual(16);
    expect(TV_TYPE.label).toBeGreaterThanOrEqual(14);
    expect(TV_TYPE.label).toBeLessThanOrEqual(16);
    expect(TV_TYPE.nav).toBe(16);
    expect(TV_TYPE.title).toBeGreaterThanOrEqual(24);
    expect(TV_TYPE.title).toBeLessThanOrEqual(32);
    expect(TV_TYPE.display).toBeGreaterThanOrEqual(24);
    expect(TV_TYPE.display).toBeLessThanOrEqual(32);
  });

  it("is ordered, with the smallest at 12 sp and the largest at 32", () => {
    expect(TV_TYPE.caption).toBeLessThan(TV_TYPE.body);
    expect(TV_TYPE.body).toBeLessThanOrEqual(TV_TYPE.nav);
    expect(TV_TYPE.nav).toBeLessThan(TV_TYPE.heading);
    expect(TV_TYPE.heading).toBeLessThan(TV_TYPE.title);
    expect(TV_TYPE.title).toBeLessThanOrEqual(TV_TYPE.display);
    expect(TV_MIN_FONT_SP).toBe(12);
    expect(TV_MAX_FONT_SP).toBe(32);
    expect(TV_MIN_BODY_SP).toBe(14);
  });
});

describe("focus ring", () => {
  it("scales 1.05 to 1.08 and draws a 2 to 3 dp border", () => {
    expect(TV_RING_STYLE.scale).toBeGreaterThanOrEqual(1.05);
    expect(TV_RING_STYLE.scale).toBeLessThanOrEqual(1.08);
    expect(TV_RING_STYLE.width).toBeGreaterThanOrEqual(2);
    expect(TV_RING_STYLE.width).toBeLessThanOrEqual(3);
    // A poster keeps room for the ring on both sides.
    expect(TV_RING_STYLE.room).toBe(TV_RING_STYLE.width * 2);
  });
});

describe("controls fit a 540 dp tall screen", () => {
  it("the nav pill, chips and buttons leave room for two rows of posters", () => {
    const { v } = overscanInsets(960, 540);
    const navBar = v + TV_CONTROL.nav + 12;
    const controlRow = TV_CONTROL.chip + 8;
    const posterRow = Math.round(TV_POSTER.gridMin * 1.5) + TV_TYPE.body + TV_TYPE.caption + 16;
    expect(navBar + controlRow + 2 * posterRow + v).toBeLessThanOrEqual(540);
  });
});

describe("poster grid on 960 x 540", () => {
  const insets = overscanInsets(960, 540);

  it("is seven across, each poster at least TV_POSTER.gridMin, inside the margins", () => {
    const cols = tvGridColumns(960, insets);
    const w = tvGridItemWidth(960, insets, cols);
    expect(cols).toBeGreaterThanOrEqual(6);
    expect(cols).toBeLessThanOrEqual(7);
    expect(w).toBeGreaterThanOrEqual(TV_POSTER.gridMin);
    expect(cols * (w + TV_RING_STYLE.room) + TV_GRID_GAP * (cols - 1)).toBeLessThanOrEqual(960 - insets.h * 2);
  });

  it("the grid geometry helpers and the layout hook agree on that", () => {
    expect(gridColumns(960, 540)).toBe(7);
    expect(gridItemWidth(960, 7)).toBe(tvGridItemWidth(960, insets, 7));
    mockWindow = { width: 960, height: 540 };
    const layout = useTVLayout();
    expect(layout.insets).toEqual({ h: 48, v: 27 });
    expect(layout.columns).toBe(7);
    expect(layout.itemWidth).toBe(tvGridItemWidth(960, insets, 7));
  });

  it.each([
    [1280, 720],
    [1920, 1080],
  ])("still fits inside the margins at %i x %i dp", (width, height) => {
    const i = overscanInsets(width, height);
    const cols = tvGridColumns(width, i);
    const w = tvGridItemWidth(width, i, cols);
    expect(w).toBeGreaterThanOrEqual(TV_POSTER.gridMin);
    expect(cols * (w + TV_RING_STYLE.room) + TV_GRID_GAP * (cols - 1)).toBeLessThanOrEqual(width - i.h * 2);
  });
});
