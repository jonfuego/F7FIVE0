import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { ALL_GENRES, activeGenreFor, genreButtonLabel, genreOptions } from "./genre-filter.ts";

const source = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("the genre list is every genre in the library, sorted, behind All", () => {
  const movies = [
    { genres: ["Drama", "Action"] },
    { genres: null },
    { genres: ["Action", "", "Comedy"] },
    {},
  ];
  assert.deepEqual(genreOptions(movies), [ALL_GENRES, "Action", "Comedy", "Drama"]);
  assert.deepEqual(genreOptions(null), [ALL_GENRES]);
});

test("a saved genre the library no longer has falls back to All", () => {
  const list = [ALL_GENRES, "Action", "Drama"];
  assert.equal(activeGenreFor(list, "Drama"), "Drama");
  assert.equal(activeGenreFor(list, "Western"), ALL_GENRES);
  assert.equal(activeGenreFor(list, ""), ALL_GENRES);
});

test("the one button says Genre, and which genre when one is picked", () => {
  assert.equal(genreButtonLabel(ALL_GENRES), "Genre");
  assert.equal(genreButtonLabel("Action"), "Genre: Action");
});

test("the Movies page has one Genre button, not a row of genre chips", () => {
  const page = source("../app/movies/page.tsx");
  assert.ok(page.includes("<GenreFilter"));
  assert.ok(!page.includes("genres.map("), "the page must not render a chip per genre");
  assert.ok(!page.includes('aria-label="Genre"'));
  const panel = source("../components/GenreFilter.tsx");
  assert.ok(panel.includes("aria-expanded={open}"));
  assert.ok(panel.includes('aria-haspopup="true"'));
  assert.ok(panel.includes('"Escape"'));
  assert.ok(panel.includes("genres.map("));
});
