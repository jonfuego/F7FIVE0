// node:test coverage for the *arr root-folder library picker's helpers.
//
// Run: node --test frontend/lib/arr-library-map.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { unchosenCount, wantsChoice, withChoice, type ArrLibraryMap } from "./arr-library-map.ts";

const lib = (id: string) => ({ id, name: `Library ${id}` });
const map = (libraries: number, roots: [string, string | null][]): ArrLibraryMap => ({
  app: "radarr",
  label: "Radarr",
  kind: "movies",
  libraries: Array.from({ length: libraries }, (_, i) => lib(String(i + 1))),
  roots: roots.map(([path, library_id]) => ({ path, library_id, from_app: true })),
  error: null,
});

test("the picker shows only with two or more libraries of the kind and a root to choose for", () => {
  assert.equal(wantsChoice(null), false);
  assert.equal(wantsChoice(map(1, [["/movies", null]])), false);
  assert.equal(wantsChoice(map(2, [])), false);
  assert.equal(wantsChoice(map(2, [["/movies", null]])), true);
  // an answer of the wrong shape (a proxy error page, an old server) shows nothing instead of breaking the page
  assert.equal(wantsChoice([] as unknown as ArrLibraryMap), false);
  assert.equal(wantsChoice({} as ArrLibraryMap), false);
});

test("choosing one root leaves the others alone, clearing sets it back to none", () => {
  const m = map(2, [["/movies", null], ["/movies4k", null]]);
  const chosen = withChoice(m, "/movies4k", "2");
  assert.deepEqual(chosen.roots.map((r) => r.library_id), [null, "2"]);
  assert.equal(unchosenCount(chosen), 1);
  assert.deepEqual(withChoice(chosen, "/movies4k", null).roots.map((r) => r.library_id), [null, null]);
  assert.equal(m.roots[1].library_id, null); // the input is not changed
});
