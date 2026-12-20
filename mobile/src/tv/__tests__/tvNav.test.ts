// The top navigation bar on a 960 x 540 dp TV: the whole bar, the Search tab included, fits between the
// overscan margins with the wordmark smaller. In Jon's couch test (first TV pass) "Sea..." was cut off.
import { readFileSync } from "fs";
import { join } from "path";

import { TV_TAB_LABELS, tvNavItems } from "../backPolicy";
import { overscanInsets } from "../layout";
import { navBarWidth, navLogoWidth, navPillWidth } from "../navFit";
import { TV_CANVAS, TV_CONTROL, TV_TYPE } from "../tvTheme";

const nav = readFileSync(join(__dirname, "..", "TVNavBar.tsx"), "utf8").replace(/\s+/g, " ");

describe("the TV nav bar fits", () => {
  const labels = tvNavItems(["index", "music", "movies", "search", "podcasts", "account"]).map((i) => i.label);

  it("has all four tabs, Search last", () => {
    expect(labels).toEqual(["Home", "Music", "Movies & Shows", "Search"]);
    expect(Object.values(TV_TAB_LABELS)).toContain("Search");
  });

  it("the wordmark and all four pills fit the width between the margins, with room to spare", () => {
    const usable = TV_CANVAS.width - overscanInsets(TV_CANVAS.width, TV_CANVAS.height).h * 2;
    expect(navBarWidth(labels)).toBeLessThanOrEqual(usable);
    // Not just barely: a longer label or a wider font keeps a quarter of the row spare.
    expect(navBarWidth(labels)).toBeLessThanOrEqual(usable * 0.75);
  });

  it("the Search pill's right edge is inside the right margin", () => {
    const usable = TV_CANVAS.width - overscanInsets(TV_CANVAS.width, TV_CANVAS.height).h * 2;
    // Items are pushed to the right edge by space-between, so what matters is that the row is not wider.
    expect(navLogoWidth() + navPillWidth("Search")).toBeLessThan(usable);
  });

  it("the wordmark is small (16 dp tall) and the labels are 16 sp", () => {
    expect(TV_CONTROL.logo).toBeLessThanOrEqual(20);
    expect(TV_TYPE.nav).toBe(16);
  });
});

describe("TVNavBar.tsx takes those sizes from the theme", () => {
  it("draws the wordmark, icons and labels at theme sizes", () => {
    expect(nav).toContain("<HiveWordmark height={TV_CONTROL.logo} />");
    expect(nav).toContain("size={TV_CONTROL.navIcon}");
    expect(nav).toContain("fontSize: TV_TYPE.nav");
    expect(nav).toContain("minHeight: TV_CONTROL.nav");
    expect(nav).not.toMatch(/fontSize: \d/);
    expect(nav).not.toContain("height={40}");
  });

  it("a pill never shrinks or wraps its label, so the bar cannot push a tab off the edge", () => {
    expect(nav).toContain("numberOfLines={1}");
    expect(nav).toContain("flexShrink: 0");
  });
});
