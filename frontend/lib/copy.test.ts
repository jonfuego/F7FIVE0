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

// The Scans and library-folder intros that used to say "folders are the base,
// webhooks are optional" were removed under Jon's no-callouts rule
// (lib/ui-copy.test.ts). The behaviour they described (folder scan always the
// base, an *arr key only adds details) is covered by the backend tests, and the
// one fact a person needs on screen is a warning, which stays: an *arr app that
// is unreachable says so on its scan row.
test("the Scans rows still warn when an *arr app could not be reached", () => {
  const rows = source("./scans-rows.ts");
  assert.ok(/unreachable|not reachable|could not be reached/i.test(rows));
});
