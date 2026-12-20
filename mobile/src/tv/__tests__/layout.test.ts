// The 10-foot layout rules (overscan, type scale, poster grid), rendered through the real TV grid hook
// with the window mocked at the sizes a Google TV reports. Numbers are the 960 x 540 dp canvas of
// tvTheme.ts; tvTheme.test.ts covers the theme itself.
import { readdirSync, readFileSync, statSync } from "fs";
import { join, relative } from "path";

import { overscanInsets, TV_MIN_BODY_SP, TV_MIN_FONT_SP, TV_MAX_FONT_SP, TV_TYPE, tvGridColumns, tvGridItemWidth, clampWidth } from "../layout";
import { TV_MIN } from "../sizes";
import { TV_GRID_GAP, TV_OVERSCAN, TV_RING_STYLE } from "../tvTheme";
import { useGrid } from "../../ui/useGrid.tv";

let mockWindow = { width: 960, height: 540 };
jest.mock("react-native", () => ({
  useWindowDimensions: () => mockWindow,
  Platform: { isTV: true, OS: "android" },
}));

const mobile = join(__dirname, "..", "..", "..");
const read = (rel: string): string => readFileSync(join(mobile, rel), "utf8");
const flat = (rel: string): string => read(rel).replace(/\s+/g, " ");

describe("overscan-safe margins", () => {
  it("is 5% of the screen, never less than 48 dp across and 27 dp down", () => {
    expect(overscanInsets(1920, 1080)).toEqual({ h: 96, v: 54 });
    expect(overscanInsets(960, 540)).toEqual({ h: 48, v: 27 });
    expect(TV_OVERSCAN).toEqual({ h: 48, v: 27 });
  });
});

describe("10-foot type scale", () => {
  it("body text and labels are 14 sp, headings and titles are larger, nothing is below 12 or above 32", () => {
    expect(TV_TYPE.body).toBe(14);
    expect(TV_TYPE.label).toBe(14);
    expect(TV_TYPE.heading).toBeGreaterThan(TV_TYPE.body);
    expect(TV_TYPE.title).toBeGreaterThan(TV_TYPE.heading);
    expect(TV_TYPE.display).toBeGreaterThanOrEqual(TV_TYPE.title);
    expect(TV_MIN_FONT_SP).toBeLessThanOrEqual(TV_TYPE.caption);
    expect(TV_MAX_FONT_SP).toBe(TV_TYPE.display);
    expect(TV_MIN_BODY_SP).toBe(14);
  });

  const tvFiles = (() => {
    const out: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(dir)) {
        if (name === "node_modules" || name === "__tests__") continue;
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p);
        else if (/\.tv\.tsx?$/.test(p) || p.includes("app-tv") || p.includes(join("src", "tv"))) out.push(relative(mobile, p).replace(/\\/g, "/"));
      }
    };
    walk(join(mobile, "src"));
    walk(join(mobile, "app-tv"));
    return out.filter((f) => /\.tsx$/.test(f));
  })();

  it("no TV screen file sets a font smaller than 12 sp", () => {
    const off: string[] = [];
    for (const f of tvFiles) {
      for (const m of read(f).matchAll(/fontSize:\s*(\d+)/g)) {
        if (Number(m[1]) < TV_MIN_FONT_SP) off.push(`${f}: ${m[0]}`);
      }
    }
    expect(off).toEqual([]);
  });

  it("no TV screen file borrows a phone text style (typography.* is 12 to 28 sp)", () => {
    const offenders = tvFiles.filter((f) => /\.\.\.typography\./.test(read(f)) || /style=\{typography\./.test(read(f)));
    expect(offenders).toEqual([]);
  });
});

describe("poster grid", () => {
  it("is seven across on a 960 x 540 dp Google TV, each poster at least 104 dp, inside the margins", () => {
    const insets = overscanInsets(960, 540);
    const cols = tvGridColumns(960, insets);
    const w = tvGridItemWidth(960, insets, cols);
    expect(cols).toBe(7);
    expect(w).toBeGreaterThanOrEqual(TV_MIN.poster);
    // Seven posters (each plus its ring room) and six gaps fit the usable width exactly or under.
    expect(cols * (w + TV_RING_STYLE.room) + TV_GRID_GAP * (cols - 1)).toBeLessThanOrEqual(960 - insets.h * 2);
  });

  it.each([
    [960, 540],
    [1280, 720],
    [1920, 1080],
    [2560, 1440],
  ])("fits inside the margins at %i x %i dp", (width, height) => {
    const insets = overscanInsets(width, height);
    const cols = tvGridColumns(width, insets);
    const w = tvGridItemWidth(width, insets, cols);
    expect(cols).toBeGreaterThanOrEqual(3);
    expect(w).toBeGreaterThanOrEqual(TV_MIN.poster);
    expect(cols * (w + TV_RING_STYLE.room) + TV_GRID_GAP * (cols - 1)).toBeLessThanOrEqual(width - insets.h * 2);
  });

  it("the shared library screens get these numbers on a TV through useGrid", () => {
    mockWindow = { width: 960, height: 540 };
    expect(useGrid()).toEqual({ columns: 7, itemWidth: 107 });
    mockWindow = { width: 1920, height: 1080 };
    expect(useGrid().columns).toBeGreaterThanOrEqual(7);
    mockWindow = { width: 960, height: 540 };
  });
});

describe("no phone layout stretched across a TV", () => {
  it("a form or reading column stops growing", () => {
    expect(clampWidth(864, 480)).toBe(480);
    expect(clampWidth(400, 480)).toBe(400);
  });

  it("sign-in is a centred 480 dp column inside the margins, with 16 sp fields, only on a TV", () => {
    const src = flat("app/login.tsx");
    expect(src).toContain("...(IS_TV ? { alignSelf: \"center\" as const, width: \"100%\" as const, maxWidth: TV_FORM_MAX_WIDTH, paddingHorizontal: TV_OVERSCAN.h, paddingVertical: TV_OVERSCAN.v, gap: spacing.md } : {})");
    expect(src).toContain("minHeight: IS_TV ? TV_CONTROL.field : MIN_TOUCH + 6");
    expect(src).toContain("fontSize: IS_TV ? TV_TYPE.button : 16");
    // The phone values are the ones that were there.
    expect(src).toContain("padding: spacing.xl, gap: spacing.md,");
    expect(src).toContain("borderWidth: IS_TV ? TV_RING_STYLE.width : TV_FOCUS.ringWidth");
  });

  it("every tab scene sits inside the overscan margins, and so do the nav bar and mini player", () => {
    expect(flat("src/screens/TabsLayout.tv.tsx")).toContain("paddingHorizontal: insets.h");
    expect(flat("src/tv/TVNavBar.tsx")).toContain("paddingHorizontal: insets.h, paddingTop: insets.v");
    expect(flat("src/ui/MiniPlayer.tv.tsx")).toContain("paddingHorizontal: insets.h, paddingBottom: insets.v");
  });

  it("the TV build has TV versions of the screen chrome and grid, and the phone's are untouched", () => {
    for (const n of ["Screen", "PageTitle", "LibraryScreen", "RefreshableGrid", "useGrid"]) {
      expect(() => read(`src/ui/${n}.tv.ts${n === "useGrid" ? "" : "x"}`)).not.toThrow();
    }
    expect(read("src/ui/useGrid.ts")).toContain("if (Math.min(width, height) >= 600) return 7;");
    expect(read("src/ui/Screen.tsx")).not.toMatch(/@\/tv\//);
    expect(read("src/ui/RefreshableGrid.tsx")).toContain("RefreshControl");
  });
});
