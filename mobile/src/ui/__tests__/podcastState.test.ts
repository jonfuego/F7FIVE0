import { episodeIndex, episodeLabel, episodeStateLabel, filterEpisodes, podcastShowPath, progressFraction, withFocusEpisode } from "../podcastState";

describe("podcast episode state", () => {
  it("words the state", () => {
    expect(episodeStateLabel({ kind: "new" }, 3600)).toBe("New");
    expect(episodeStateLabel({ kind: "played" }, 3600)).toBe("Played");
    expect(episodeStateLabel({ kind: "in_progress", position_sec: 600 }, 3600)).toBe("50 min left");
    expect(episodeStateLabel({ kind: "in_progress", position_sec: 3590 }, 3600)).toBe("1 min left");
    expect(episodeStateLabel({ kind: "in_progress", position_sec: 600 }, 5400)).toBe("1 hr 20 min left");
    expect(episodeStateLabel({ kind: "in_progress", position_sec: 600 }, null)).toBe("Resume at 10:00");
  });

  it("measures progress between 0 and 1", () => {
    expect(progressFraction({ kind: "in_progress", position_sec: 900 }, 3600)).toBe(0.25);
    expect(progressFraction({ kind: "in_progress", position_sec: 9000 }, 3600)).toBe(1);
    expect(progressFraction({ kind: "new" }, 3600)).toBe(0);
    expect(progressFraction({ kind: "played" }, 3600)).toBe(1);
  });

  it("filters a show's episodes: unplayed and downloaded", () => {
    const eps = [
      { id: "a", state: { kind: "new" } as const },
      { id: "b", state: { kind: "played" } as const },
      { id: "c", state: { kind: "in_progress", position_sec: 5 } as const },
    ];
    const downloaded = (id: string) => id === "b";
    expect(filterEpisodes(eps, "all", downloaded).map((e) => e.id)).toEqual(["a", "b", "c"]);
    expect(filterEpisodes(eps, "unplayed", downloaded).map((e) => e.id)).toEqual(["a", "c"]);
    expect(filterEpisodes(eps, "downloaded", downloaded).map((e) => e.id)).toEqual(["b"]);
  });
});


describe("In progress items say which episode they are", () => {
  it("leads with the season and number when the feed has them", () => {
    expect(episodeLabel({ title: "The long road", season: 2, episode: 14 })).toBe("S2 E14 \u00b7 The long road");
    expect(episodeLabel({ title: "The long road", season: null, episode: 14 })).toBe("E14 \u00b7 The long road");
    expect(episodeLabel({ title: "The long road", season: 3, episode: null })).toBe("The long road");
    expect(episodeLabel({ title: "The long road" })).toBe("The long road");
  });

  it("does not repeat a number the title already starts with", () => {
    expect(episodeLabel({ title: "Episode 14: The long road", episode: 14 })).toBe("Episode 14: The long road");
    expect(episodeLabel({ title: "#14 The long road", episode: 14 })).toBe("#14 The long road");
    expect(episodeLabel({ title: "Ep. 14 - The long road", season: 2, episode: 14 })).toBe("Ep. 14 - The long road");
    expect(episodeLabel({ title: "14. The long road", episode: 14 })).toBe("14. The long road");
  });

  it("falls back to a bare number when the title is empty", () => {
    expect(episodeLabel({ title: "", episode: 5 })).toBe("E5");
    expect(episodeLabel({ title: "  " })).toBe("Episode");
  });

  it("finds the episode a tap should open on the show screen", () => {
    const eps = [{ id: "a" }, { id: "b" }, { id: "c" }];
    expect(episodeIndex(eps, "b")).toBe(1);
    expect(episodeIndex(eps, "zzz")).toBe(-1);
    expect(episodeIndex(eps, undefined)).toBe(-1);
  });
});

describe("the Podcasts In progress rail", () => {
  const { readFileSync } = jest.requireActual("fs") as typeof import("fs");
  const { join } = jest.requireActual("path") as typeof import("path");
  const flat = (rel: string): string => readFileSync(join(__dirname, "..", "..", "..", rel), "utf8").replace(/\s+/g, " ");

  it("opens the episode on its show instead of playing, and offers Mark listened", () => {
    const home = flat("app/(tabs)/podcasts/index.tsx");
    expect(home).toContain("<InProgressItem");
    expect(home).toContain("router.push(`/podcasts/show/${ep.podcast_id}?episode=${ep.id}`)");
    expect(home).not.toContain("onPress={() => void resume(ep)}");
    const item = flat("src/ui/InProgressItem.tsx");
    expect(item).toContain("episodeLabel(ep)");
    expect(item).toContain("Mark listened");
    expect(flat("app/(tabs)/podcasts/index.tsx")).toContain("setEpisodePlayed(api, ep.id, true)");
  });

  it("the show screen scrolls to and marks the episode named in the link", () => {
    const show = flat("app/(tabs)/podcasts/show/[id].tsx");
    expect(show).toContain("useLocalSearchParams<{ id: string; episode?: string }>()");
    expect(show).toContain("episodeIndex(shown, focusEpisode)");
    // An episode past the newest 500 comes from the server as `focus`, asked for by id.
    expect(show).toContain("usePodcast(id, episode)");
    expect(show).toContain("withFocusEpisode(episodes, focus)");
  });
});

describe("an In progress episode older than the show's newest 500", () => {
  const ep = (i: number) => ({ id: `e${i}`, state: { kind: "in_progress", position_sec: 5 } as const });
  // The server sends newest first and at most 500: episode 0 is the newest.
  const all = Array.from({ length: 520 }, (_, i) => ep(i));
  const page = all.slice(0, 500);

  it("the plain page does not hold it (the old dead end)", () => {
    expect(episodeIndex(page, "e510")).toBe(-1);
  });

  it("the show screen's list holds it once the server sends it as the focus episode", () => {
    const shown = filterEpisodes(withFocusEpisode(page, all[510]), "all", () => false);
    expect(shown).toHaveLength(501);
    expect(episodeIndex(shown, "e510")).toBe(500);
    expect(episodeIndex(shown, "e0")).toBe(0);
  });

  it("an episode already in the page is not listed twice", () => {
    const shown = withFocusEpisode(page, all[3]);
    expect(shown).toHaveLength(500);
    expect(episodeIndex(shown, "e3")).toBe(3);
  });

  it("no focus episode leaves the page alone", () => {
    expect(withFocusEpisode(page, null)).toEqual(page);
    expect(withFocusEpisode(page, undefined)).toEqual(page);
  });

  it("the show request names the episode so the server returns it", () => {
    expect(podcastShowPath("p1", "e510")).toBe("/api/podcasts/p1?limit=500&episode=e510");
    expect(podcastShowPath("p 1")).toBe("/api/podcasts/p%201?limit=500");
  });
});
