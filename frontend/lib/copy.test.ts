import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";

const source = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("saving path mappings points to Scan now whether or not stored paths moved", () => {
  const page = source("../app/admin/PathMappingsSection.tsx");
  assert.ok(page.includes("updated, and watch history was kept. Run Scan now under Scans."));
  assert.ok(page.includes("Saved. Run Scan now under Scans so the files are found."));
});

test("the web app has no Sync now copy", () => {
  const matches: string[] = [];
  function walk(dir: URL) {
    for (const file of readdirSync(dir, { withFileTypes: true })) {
      if (file.isDirectory()) walk(new URL(`${file.name}/`, dir));
      else if (/\.[cm]?[jt]sx?$/.test(file.name) && !/\.test\./.test(file.name)) {
        const url = new URL(file.name, dir);
        if (/\bsync now\b/i.test(readFileSync(url, "utf8"))) matches.push(url.pathname);
      }
    }
  }
  for (const dir of ["../app/", "../components/", "../lib/"]) walk(new URL(dir, import.meta.url));
  assert.deepEqual(matches, []);
});

test("Scans describes folders as the base and webhooks as optional", () => {
  const page = source("../app/admin/ScansSection.tsx");
  assert.ok(page.includes("Movies, TV and Music always scan their folders."));
  assert.ok(page.includes("Webhooks are optional: new media is found by the next scheduled scan"));
});

test("library settings explain that an app key adds details without taking over the folders", () => {
  assert.ok(source("../app/admin/ArrSection.tsx").includes("keep their folder scan and lose the ${label} details"));
  assert.ok(source("../app/admin/LibraryFoldersSection.tsx").includes("Scanned by F7FIVE0."));
});