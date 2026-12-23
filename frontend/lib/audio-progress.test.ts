import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { audioProgressText } from "./audio-progress.ts";
import { settingsTiles } from "./admin-dashboard.ts";

const source = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("the readout shows failed tracks apart from pending ones", () => {
  assert.equal(audioProgressText({ analyzed: 40, total: 100, pending: 60, failed: 0 }), "40 of 100 tracks analyzed (60 pending)");
  assert.equal(
    audioProgressText({ analyzed: 90, total: 100, pending: 7, failed: 3 }),
    "90 of 100 tracks analyzed (7 pending, 3 failed)",
  );
  assert.equal(audioProgressText({ analyzed: 97, total: 100, pending: 0, failed: 3 }), "97 of 100 tracks analyzed (3 failed)");
  assert.equal(audioProgressText({ analyzed: 100, total: 100, pending: 0, failed: 0 }), "100 of 100 tracks analyzed");
  assert.equal(audioProgressText({ analyzed: 0, total: 0, pending: 0, failed: 0 }), "No music to analyze.");
  // An older server that does not send `failed` still reads the same.
  assert.equal(audioProgressText({ analyzed: 1, total: 2, pending: 1 }), "1 of 2 tracks analyzed (1 pending)");
});

test("the settings tile mentions failed tracks", () => {
  const tiles = settingsTiles({
    users: null, folders: null, scanSummary: null, metadata: null, arr: null, remote: null, updates: null,
    audio: { analyzed: 90, total: 100, pending: 7, failed: 3 },
  });
  assert.equal(tiles.find((t) => t.id === "audio-analysis")?.status, "90 of 100 tracks done, 3 failed");
});

test("the Audio analysis section has a Retry failed button that calls the retry endpoint", () => {
  const section = source("../app/admin/AudioAnalysisSection.tsx");
  assert.ok(section.includes("/api/admin/audio/retry-failed"));
  assert.ok(section.includes("Retry failed"));
  assert.ok(section.includes("(progress.failed ?? 0) > 0"));
});
