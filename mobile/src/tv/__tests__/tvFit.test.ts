// Every TV screen's fixed widths fit inside a 960 dp screen minus the overscan margins (864 dp). Checked
// two ways against the 960 x 540 canvas: (1) every width a TV source file writes is a theme token, and
// every token fits; (2) each screen's side-by-side fixed widths, added up with their gaps, fit. Also: no TV
// file sets a font by number, so the type scale stays in tvTheme.
import { readdirSync, readFileSync, statSync } from "fs";
import { join, relative } from "path";

import { gridColumns, gridItemWidth } from "../gridGeometry";
import { overscanInsets } from "../layout";
import { controlRowWidth } from "../rowFit";
import { TV_CANVAS, TV_CONTROL, TV_GRID_GAP, TV_MAX_FONT_SP, TV_MIN_FONT_SP, TV_POSTER, TV_RING_STYLE, TV_TYPE, TV_WIDTH } from "../tvTheme";
import { navBarWidth } from "../navFit";

const mobile = join(__dirname, "..", "..", "..");
const read = (rel: string): string => readFileSync(join(mobile, rel), "utf8");

const insets = overscanInsets(TV_CANVAS.width, TV_CANVAS.height);
const USABLE = TV_CANVAS.width - insets.h * 2;

/** Every file that draws a TV screen or a TV piece of one. */
const tvFiles = (() => {
  const out: string[] = [];
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      if (name === "node_modules" || name === "__tests__") continue;
      const p = join(dir, name);
      if (statSync(p).isDirectory()) walk(p);
      else if (/\.tsx$/.test(p) && (/\.tv\.tsx$/.test(p) || p.includes("app-tv") || p.includes(join("src", "tv")))) out.push(relative(mobile, p).replace(/\\/g, "/"));
    }
  };
  walk(join(mobile, "src"));
  walk(join(mobile, "app-tv"));
  return out;
})();

describe("the 960 x 540 dp screen", () => {
  it("leaves 864 dp between the margins", () => {
    expect(TV_CANVAS).toEqual({ width: 960, height: 540 });
    expect(insets).toEqual({ h: 48, v: 27 });
    expect(USABLE).toBe(864);
  });

  it("finds the TV screen files (so the scans below cannot pass by reading nothing)", () => {
    expect(tvFiles.length).toBeGreaterThan(40);
    for (const f of ["app-tv/browse.tv.tsx", "app-tv/search.tv.tsx", "src/ui/HubScreen.tv.tsx", "src/tv/FilterPanel.tsx", "src/video/tvPlayerUi.tv.tsx", "src/screens/tv/MovieDetail.tv.tsx"]) {
      expect(tvFiles).toContain(f);
    }
  });
});

describe("fixed widths are theme tokens, and every token fits", () => {
  it("every width in the theme is at most the usable width", () => {
    for (const [name, w] of Object.entries(TV_WIDTH)) expect({ name, fits: w <= USABLE }).toEqual({ name, fits: true });
    expect(TV_POSTER.wide).toBeLessThanOrEqual(USABLE);
    expect(TV_POSTER.row).toBeLessThanOrEqual(USABLE);
  });

  it("no TV file writes a width over 64 dp as a bare number", () => {
    const bare: string[] = [];
    for (const f of tvFiles) {
      for (const m of read(f).matchAll(/\b(?:width|minWidth|maxWidth):\s*(\d+)\b/g)) {
        if (Number(m[1]) > 64) bare.push(`${f}: ${m[0]}`);
      }
      for (const m of read(f).matchAll(/\b(?:width|size)=\{(\d+)\}/g)) {
        if (Number(m[1]) > 64) bare.push(`${f}: ${m[0]}`);
      }
    }
    expect(bare).toEqual([]);
  });

  it("no TV file sets a font by number: every size is a TV_TYPE token between 12 and 32 sp", () => {
    const literal: string[] = [];
    const tokens: string[] = [];
    for (const f of tvFiles) {
      for (const m of read(f).matchAll(/fontSize:\s*([^,}\n]+)/g)) {
        const v = m[1].trim();
        const t = /^TV_TYPE\.(\w+)$/.exec(v);
        if (!t) literal.push(`${f}: fontSize: ${v}`);
        else tokens.push(t[1]);
      }
    }
    expect(literal).toEqual([]);
    expect(tokens.length).toBeGreaterThan(30);
    for (const t of tokens) {
      const sp = (TV_TYPE as Record<string, number>)[t];
      expect({ t, ok: sp >= TV_MIN_FONT_SP && sp <= TV_MAX_FONT_SP }).toEqual({ t, ok: true });
    }
  });
});

describe("each screen's side-by-side fixed widths fit between the margins", () => {
  const cols = gridColumns(TV_CANVAS.width, TV_CANVAS.height);
  const item = gridItemWidth(TV_CANVAS.width, cols);

  it("top navigation: the wordmark and four tabs", () => {
    expect(navBarWidth(["Home", "Music", "Movies & Shows", "Search"])).toBeLessThanOrEqual(USABLE);
  });

  it("hubs: the type selector and the Filter & sort button", () => {
    expect(controlRowWidth(["All", "Movies", "TV Shows", "Music Videos", "Collections"])).toBeLessThanOrEqual(USABLE);
    expect(controlRowWidth(["All", "Artists", "Albums", "Songs", "Mixes"])).toBeLessThanOrEqual(USABLE);
  });

  it("poster grids and Collections: the columns, their ring room and the gaps", () => {
    expect(cols * (item + TV_RING_STYLE.room) + TV_GRID_GAP * (cols - 1)).toBeLessThanOrEqual(USABLE);
  });

  it("Home: the details panel's text and a first card of each size", () => {
    expect(TV_WIDTH.reading).toBeLessThanOrEqual(USABLE);
    expect(TV_POSTER.wide + TV_RING_STYLE.room + TV_GRID_GAP + TV_POSTER.row + TV_RING_STYLE.room).toBeLessThanOrEqual(USABLE);
  });

  it("detail screens: the poster, the gap and at least 240 dp of text", () => {
    expect(TV_WIDTH.detailPoster + 16 + 240).toBeLessThanOrEqual(USABLE);
  });

  it("the album screen: the cover, the gap and at least 240 dp of text", () => {
    expect(TV_WIDTH.albumArt + 24 + 240).toBeLessThanOrEqual(USABLE);
  });

  it("sign-in: the form column", () => {
    expect(TV_WIDTH.form).toBeLessThanOrEqual(USABLE);
  });

  it("the Filter & sort panel and the player's options panel sit inside the right margin", () => {
    expect(TV_WIDTH.filterPanel).toBeLessThanOrEqual(USABLE);
    expect(TV_WIDTH.playerPanel + insets.h).toBeLessThanOrEqual(TV_CANVAS.width);
    expect(TV_WIDTH.upNext + insets.h).toBeLessThanOrEqual(TV_CANVAS.width);
  });

  it("the player's button row at its widest: Skip, then Subtitles, Audio and Quality at their value cap", () => {
    const pad = 12 * 2;
    const icon = TV_CONTROL.iconGlyph;
    const gap = 12;
    const track = pad + icon + gap + TV_WIDTH.trackValue;
    const skip = 24 * 2 + icon + 8 + Math.ceil("Skip intro".length * TV_TYPE.button * 0.6);
    expect(skip + 3 * track + 3 * 16).toBeLessThanOrEqual(USABLE);
  });
});
