import { readFileSync } from "fs";
import { join } from "path";

// The Home rail holds movies, shows, albums and podcasts in progress, so its
// title must not say "Watching". A source-text check: HomeScreen is a screen
// with no pure helper to call, and the label is the whole behaviour.
const source = readFileSync(join(__dirname, "..", "HomeScreen.tsx"), "utf8");

describe("Home continue rail", () => {
  it("is titled Continue, not Continue Watching", () => {
    expect(source).not.toContain("Continue Watching");
    expect(source).toMatch(/<Text style=\{styles\.rail\}>Continue<\/Text>/);
  });
});

// The Android TV Home rail has its own title (see below). The TV Home builds its
// rows from src/tv/homeRows.ts, so the title is checked there.
const tvRows = readFileSync(join(__dirname, "..", "..", "tv", "homeRows.ts"), "utf8");

describe("TV continue rail", () => {
  // Jon's choice for the TV (12-20): the first Home row reads "Continue Watching". The phone keeps
  // "Continue" (above), because its rail also holds albums and podcasts.
  it("is titled Continue Watching on the TV", () => {
    expect(tvRows).toContain('{ key: "continue", title: "Continue Watching", wide: true, items: cont }');
    expect(tvRows).not.toContain('title: "Continue",');
  });

  it("the phone's rail title is not changed by it", () => {
    expect(source).not.toContain("Continue Watching");
  });
});
