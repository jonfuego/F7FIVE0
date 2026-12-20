import { episodeCode, formatTime, playHref, playLabel, resumeFor, showPrimary, type EpisodeLike } from "../detailModel";

describe("Play / Resume is the first button", () => {
  it("resumes an unfinished file once it is past the first 30 seconds, and otherwise plays from the start", () => {
    expect(resumeFor({ position_sec: 2310, completed_at: null })).toBe(2310);
    expect(resumeFor({ position_sec: 30, completed_at: null })).toBe(0);
    expect(resumeFor({ position_sec: 31, completed_at: null })).toBe(31);
    expect(resumeFor({ position_sec: 2310, completed_at: "2026-12-01" })).toBe(0);
    expect(resumeFor(null)).toBe(0);
    expect(resumeFor(undefined)).toBe(0);
  });

  it("says Resume from the saved time, or Play", () => {
    expect(playLabel(0)).toBe("Play");
    expect(playLabel(2310)).toBe("Resume from 38m");
    expect(playLabel(3725)).toBe("Resume from 1h 2m");
    expect(formatTime(59)).toBe("0m");
  });

  it("sends the saved position to the player, 0 for From beginning, and nothing for a plain Play", () => {
    expect(playHref("f1")).toBe("/watch/f1");
    expect(playHref("f1", 2310)).toBe("/watch/f1?resume=2310");
    expect(playHref("f1", 0)).toBe("/watch/f1?resume=0");
    expect(playHref("f1", 61.9)).toBe("/watch/f1?resume=61");
  });
});

describe("a show's first button", () => {
  const ep = (n: number, over: Partial<EpisodeLike> = {}): EpisodeLike => ({ id: `e${n}`, season_number: 1, episode_number: n, title: `T${n}`, media_files: [{ id: `f${n}` }], ...over });

  it("Resumes an episode in progress and Plays one not started, naming the episode", () => {
    expect(showPrimary(ep(3), { f3: { position_sec: 400, completed_at: null } })).toEqual({ label: "Resume S1 E3 · T3", fileId: "f3", href: "/watch/f3" });
    expect(showPrimary(ep(3), {})).toEqual({ label: "Play S1 E3 · T3", fileId: "f3", href: "/watch/f3" });
    expect(showPrimary(ep(3, { title: null }), {}).label).toBe("Play S1 E3");
  });

  it("has no target when there is nothing to play, and says so", () => {
    expect(showPrimary(null, {})).toEqual({ label: "Nothing to play yet", fileId: null, href: null });
    expect(showPrimary(ep(1, { media_files: [] }), {}).href).toBeNull();
  });

  it("names an episode the way the phone does", () => {
    expect(episodeCode({ season_number: 2, episode_number: 10 })).toBe("S2 E10");
  });
});
