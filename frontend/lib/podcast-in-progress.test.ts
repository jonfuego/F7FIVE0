// node:test coverage for the Podcasts "In progress" rows: which episode each
// one is, Mark listened, and a tap that opens the episode instead of playing.
//
// Run: node --test frontend/lib/podcast-in-progress.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import * as S from "./podcast-state.ts";

const DOT = "\u00b7";

test("an In progress row says which episode it is", () => {
  assert.equal(S.episodeLabel({ title: "The long road", season: 2, episode: 14 }), `S2 E14 ${DOT} The long road`);
  assert.equal(S.episodeLabel({ title: "The long road", season: null, episode: 14 }), `E14 ${DOT} The long road`);
  assert.equal(S.episodeLabel({ title: "The long road", season: 3, episode: null }), "The long road");
  assert.equal(S.episodeLabel({ title: "The long road" }), "The long road");
});

test("a number the title already starts with is not repeated", () => {
  assert.equal(S.episodeLabel({ title: "Episode 14: The long road", episode: 14 }), "Episode 14: The long road");
  assert.equal(S.episodeLabel({ title: "#14 The long road", episode: 14 }), "#14 The long road");
  assert.equal(S.episodeLabel({ title: "Ep. 14 - The long road", season: 2, episode: 14 }), "Ep. 14 - The long road");
  assert.equal(S.episodeLabel({ title: "14. The long road", episode: 14 }), "14. The long road");
});

test("an empty title falls back to the number, then to a plain word", () => {
  assert.equal(S.episodeLabel({ title: "", episode: 5 }), "E5");
  assert.equal(S.episodeLabel({ title: "  " }), "Episode");
});

test("a tap on an In progress row opens the episode on its show", () => {
  assert.equal(S.podcastEpisodePath("p1", "e9"), "/podcasts/p1?episode=e9");
  assert.equal(S.podcastEpisodePath("p 1", "e/9"), "/podcasts/p%201?episode=e%2F9");
});

test("marking listened takes the episode off the rail and leaves the others", () => {
  const rail = [{ id: "a" }, { id: "b" }, { id: "c" }];
  assert.deepEqual(S.withoutEpisode(rail, "b").map((e) => e.id), ["a", "c"]);
  assert.deepEqual(S.withoutEpisode(rail, "zzz").map((e) => e.id), ["a", "b", "c"]);
  assert.equal(rail.length, 3, "the list it was given is not changed");
});

test("the show asks for the linked episode, and lists it even when it is past the page", () => {
  assert.equal(S.podcastShowRequest("p1", 200, 0), "/api/library/podcasts/p1?limit=200&offset=0");
  assert.equal(S.podcastShowRequest("p1", 200, 0, "e9"), "/api/library/podcasts/p1?limit=200&offset=0&episode=e9");
  const page = [{ id: "a" }, { id: "b" }];
  assert.deepEqual(S.withFocusEpisode(page, { id: "z" }).map((e) => e.id), ["a", "b", "z"]);
  assert.deepEqual(S.withFocusEpisode(page, { id: "b" }).map((e) => e.id), ["a", "b"], "not listed twice");
  assert.deepEqual(S.withFocusEpisode(page, null), page);
});

function flat(rel: string): string {
  return readFileSync(new URL(rel, import.meta.url), "utf8").replace(/\s+/g, " ");
}

test("the web Podcasts page: the row opens the episode and offers Mark listened, it does not play", () => {
  const src = flat("../app/podcasts/page.tsx");
  const row = src.slice(src.indexOf("function InProgressRow"), src.indexOf("function AddShows"));
  assert.ok(row.length > 100, "found the In progress row");
  assert.ok(row.includes("episodeLabel(ep)"));
  assert.ok(row.includes("podcastEpisodePath(ep.podcast_id, ep.id)"));
  assert.ok(row.includes("Mark listened"));
  assert.ok(!row.includes("playNow"), "tapping the row must not start playback");
  assert.ok(src.includes("/api/library/podcasts/episodes/${ep.id}/played"), "reuses the existing played endpoint");
  assert.ok(src.includes("withoutEpisode("));
});

test("the web show page scrolls to and marks the episode named in the link", () => {
  const src = flat("../app/podcasts/[id]/page.tsx");
  assert.ok(src.includes("podcastShowRequest(id, PAGE, offset, focusId)"));
  assert.ok(src.includes("withFocusEpisode(detail.episodes, detail.focus)"));
  assert.ok(src.includes("scrollIntoView"));
  assert.ok(src.includes('data-focused={focused ? "true" : undefined}'));
});
