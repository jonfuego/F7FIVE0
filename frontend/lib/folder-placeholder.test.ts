// node:test coverage for the library-folder example text.
//
// Run: node --test frontend/lib/folder-placeholder.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { folderPlaceholder } from "./folder-placeholder.ts";

test("every library kind shows a drive path and a network path, not just movies and podcasts", () => {
  assert.equal(folderPlaceholder("movies"), "D:\\Movies or \\\\nas\\media\\Movies");
  assert.equal(folderPlaceholder("podcasts"), "D:\\Podcasts or \\\\nas\\media\\Podcasts");
  assert.equal(folderPlaceholder("tv"), "D:\\TV or \\\\nas\\media\\TV");
  assert.equal(folderPlaceholder("music"), "D:\\Music or \\\\nas\\media\\Music");
  assert.equal(folderPlaceholder("music_videos"), "D:\\MusicVideos or \\\\nas\\media\\MusicVideos");
});

test("an unknown kind still gets an example", () => {
  assert.equal(folderPlaceholder("books"), "D:\\Media or \\\\nas\\media\\Media");
});
