// node:test coverage for the Admin > Scans rows: which source drives each row,
// which buttons are on and why not, what Scan all starts, and the folded line.
//
// Run: node --test frontend/lib/scans-rows.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import {
  ARR_STALE_MS, MISSING_FILES_HREF, buildScanRows, clockTime, scanAllPlan, scanErrors, scanRowHref,
  leftAloneFooter, leftAloneItemText, scansSummary, shownRowFromSearch,
  type ArrApps, type ArrSyncLike, type FolderScanLike, type MusicVideosLike, type PodcastRefreshLike,
  type ScanInputs, type ScanRow,
} from "./scans-rows.ts";

const NONE: ArrApps = { radarr: false, sonarr: false, lidarr: false };
const FOLDERS = { movies: 1, tv: 1, music: 1, music_videos: 1, podcasts: 1 };

const idleFolder: FolderScanLike = {
  state: "idle", finished_at: null, scope: null, libraries: {}, last_error: null,
};
const idleMv: MusicVideosLike = {
  state: "idle", finished_at: null, total: 0, count: 0, added: 0, missing: 0, errors: 0, last_error: null,
};
const idleArr: ArrSyncLike = { state: "idle", finished_at: null, current_app: null, apps: {}, last_error: null };
const idlePodcasts: PodcastRefreshLike = {
  state: "idle", finished_at: null, total: 0, count: 0, added: 0, errors: 0, last_error: null,
};

function inputs(over: Partial<ScanInputs> = {}): ScanInputs {
  return {
    apps: NONE, folders: FOLDERS, folder: idleFolder, musicVideos: idleMv, arr: idleArr,
    podcastRefresh: idlePodcasts, now: Date.parse("2026-10-11T12:00:00Z"), ...over,
  };
}

function row(rows: ScanRow[], id: string): ScanRow {
  const r = rows.find((x) => x.id === id);
  assert.ok(r, `row ${id} is missing`);
  return r;
}

// -- order and which rows exist ----------------------------------------------
test("row order is Movies, TV, Music, Music videos, Podcasts, Podcast feeds", () => {
  const rows = buildScanRows(inputs({ apps: { radarr: true, sonarr: true, lidarr: true } }));
  assert.deepEqual(rows.map((r) => r.id), [
    "movies", "tv", "music", "music_videos", "podcasts", "podcast_feeds",
  ]);
  assert.deepEqual(rows.map((r) => r.label), [
    "Movies", "TV", "Music", "Music videos", "Podcasts", "Podcast feeds",
  ]);
});

test("there is no separate *arr sync row, whatever is set (B1.4)", () => {
  const everything = [NONE, { radarr: true, sonarr: true, lidarr: true }, { ...NONE, radarr: true }, null];
  for (const apps of everything) {
    const rows = buildScanRows(inputs({ apps }));
    assert.ok(rows.every((r) => (r.id as string) !== "arr"), JSON.stringify(apps));
    assert.ok(rows.every((r) => r.label !== "*arr sync"), JSON.stringify(apps));
  }
});

test("the Music videos row always appears, even with no folder or no status yet", () => {
  assert.ok(buildScanRows(inputs()).some((r) => r.id === "music_videos"));
  const bare = buildScanRows({ apps: null, folders: null, folder: null, musicVideos: null, arr: null });
  assert.ok(bare.some((r) => r.id === "music_videos"));
});

// -- the source behind each library -------------------------------------------
test("first pass counts appear only on their row without replacing the brake hint", () => {
  const rows = buildScanRows(inputs({ folder: {
    ...idleFolder,
    libraries: { movies: { state: "done", warnings: ["Check the folder is mounted."] } },
    first_pass_reports: { movies: { matched: 2, kept: 1, missing: 3, new: 4, duplicates: 1, unavailable: 5 } },
  } }));
  const movies = row(rows, "movies");
  assert.equal(movies.firstPassHint, "First scan: 2 matched by path, 1 kept on disk, 3 not found, 4 new, 1 fold candidate, 5 on unavailable folders.");
  assert.equal(movies.hint?.text, "Check the folder is mounted.");
  assert.equal(row(rows, "tv").firstPassHint, undefined);
});

test("Music is driven by the folder scan when Lidarr is not set", () => {
  const music = row(buildScanRows(inputs()), "music");
  assert.equal(music.source, "folder scan");
  assert.deepEqual(music.action, { kind: "folder", library: "music" });
  assert.equal(music.canStart, true);
  assert.equal(music.disabledReason, null);
});

test("Music scans its folders and adds Lidarr details when the key is set", () => {
  const music = row(buildScanRows(inputs({ apps: { ...NONE, lidarr: true } })), "music");
  assert.equal(music.source, "folder scan + Lidarr details");
  assert.deepEqual(music.action, { kind: "folder", library: "music" });
  assert.equal(music.canStart, true);
});

test("Music stays startable with or without Lidarr (the 2026-10-11 gap)", () => {
  for (const lidarr of [false, true]) {
    const music = row(buildScanRows(inputs({ apps: { ...NONE, lidarr } })), "music");
    assert.equal(music.canStart, true, `lidarr=${lidarr}`);
  }
});

test("Movies and TV follow Radarr and Sonarr being set", () => {
  const folderRows = buildScanRows(inputs());
  assert.equal(row(folderRows, "movies").source, "folder scan");
  assert.equal(row(folderRows, "tv").source, "folder scan");

  const arrRows = buildScanRows(inputs({ apps: { radarr: true, sonarr: true, lidarr: false } }));
  assert.equal(row(arrRows, "movies").source, "folder scan + Radarr details");
  assert.deepEqual(row(arrRows, "movies").action, { kind: "folder", library: "movies" });
  assert.equal(row(arrRows, "tv").source, "folder scan + Sonarr details");
  assert.equal(row(arrRows, "music").source, "folder scan", "no Lidarr: music still uses the folder scan");

  const mixed = buildScanRows(inputs({ apps: { radarr: true, sonarr: false, lidarr: false } }));
  assert.equal(row(mixed, "movies").source, "folder scan + Radarr details");
  assert.equal(row(mixed, "tv").source, "folder scan");
});

test("a library with an *arr app still needs a folder", () => {
  const rows = buildScanRows(inputs({
    apps: { ...NONE, lidarr: true }, folders: { movies: 1, tv: 1, music: 0, music_videos: 1 },
  }));
  assert.equal(row(rows, "music").canStart, false);
});

test("the music videos row uses the music videos scan", () => {
  const mv = row(buildScanRows(inputs()), "music_videos");
  assert.equal(mv.source, "music videos scan");
  assert.deepEqual(mv.action, { kind: "music_videos" });
});

// -- buttons and the reason they are off ---------------------------------------
test("a folder row with no folder is off and says to add one", () => {
  const rows = buildScanRows(inputs({ folders: { movies: 1, tv: 1, music: 0, music_videos: 0 } }));
  const music = row(rows, "music");
  assert.equal(music.canStart, false);
  assert.equal(music.disabledReason, "Add a Music folder under Library folders first.");
  assert.equal(row(rows, "music_videos").disabledReason, "Add a Music videos folder under Library folders first.");
  assert.equal(row(rows, "movies").canStart, true);
});

test("while the folder scan runs, every folder row is off and the running one says so", () => {
  const folder: FolderScanLike = {
    state: "running", finished_at: null, scope: null,
    libraries: {
      movies: { state: "done", total: 10, seen: 10, added: 10 },
      tv: { state: "running", total: 100, seen: 40 },
    },
    last_error: null,
  };
  const rows = buildScanRows(inputs({ folder }));
  assert.equal(row(rows, "movies").state, "idle");
  assert.equal(row(rows, "movies").disabledReason, "A folder scan is already running.");
  const tv = row(rows, "tv");
  assert.equal(tv.state, "running");
  assert.equal(tv.disabledReason, "Scanning now.");
  assert.deepEqual(tv.progress, { done: 40, total: 100, percent: 40 });
  assert.equal(tv.result, "Scanning folders: 40 of 100 files");
  // Music is waiting its turn inside the same scan.
  const music = row(rows, "music");
  assert.equal(music.state, "running");
  assert.equal(music.result, "Waiting its turn");
  // The music videos scan is a different job and stays startable.
  assert.equal(row(rows, "music_videos").canStart, true);
});

test("a scan of one library leaves the other rows as they were", () => {
  const folder: FolderScanLike = {
    state: "running", finished_at: "2026-10-11T11:00:00Z", scope: ["music"],
    libraries: { movies: { state: "done", total: 5, seen: 5, added: 5 } },
    last_error: null,
  };
  const rows = buildScanRows(inputs({ folder }));
  assert.equal(row(rows, "music").state, "running");
  assert.equal(row(rows, "movies").state, "idle", "not in scope, keeps its last result");
  assert.equal(row(rows, "tv").state, "never", "not in scope and never scanned");
});

test("everything is off, with a reason, until the statuses are known", () => {
  const rows = buildScanRows({ apps: null, folders: null, folder: null, musicVideos: null, arr: null });
  assert.ok(rows.every((r) => !r.canStart && r.disabledReason === "Still checking."));
});

test("the details stage uses the same row and leaves unrelated libraries available", () => {
  const arr: ArrSyncLike = {
    state: "running", finished_at: null, current_app: "radarr",
    apps: { radarr: { state: "running", synced: 0, errors: 0 }, lidarr: { state: "queued", synced: 0, errors: 0 } },
    last_error: null,
  };
  const rows = buildScanRows(inputs({ apps: { radarr: true, sonarr: true, lidarr: true }, arr }));
  assert.equal(row(rows, "movies").state, "running");
  assert.equal(row(rows, "movies").disabledReason, "Scanning now.");
  assert.equal(row(rows, "music").result, "Waiting its turn");
  assert.equal(row(rows, "tv").state, "never");
  assert.equal(row(rows, "tv").canStart, true);
  assert.equal(row(rows, "movies").result, "Getting Radarr details");
});

// -- state and result text -------------------------------------------------------
test("states: never, idle, running, error", () => {
  assert.equal(row(buildScanRows(inputs()), "movies").state, "never");
  assert.equal(row(buildScanRows(inputs()), "movies").result, "Not scanned yet");

  const done: FolderScanLike = {
    state: "idle", finished_at: "2026-10-11T11:55:00Z", scope: null,
    libraries: {
      movies: { state: "done", total: 12, seen: 12, added: 12, missing: 1 },
      tv: { state: "failed", seen: 3 },
      music: { state: "done", seen: 20, added: 18, errors: 2 },
    },
    last_error: "music scan failed: share went away",
  };
  const rows = buildScanRows(inputs({ folder: done }));
  const movies = row(rows, "movies");
  assert.equal(movies.state, "idle");
  assert.equal(movies.result, "12 files seen, 12 added, 1 missing");
  assert.equal(movies.when, "Finished 5 minutes ago");
  assert.equal(row(rows, "tv").state, "error");
  assert.equal(row(rows, "tv").result, "Failed");
  assert.equal(row(rows, "music").state, "error", "a finished library with errors needs a look");
  assert.equal(row(rows, "music").result, "20 files seen, 18 added, 2 errors");
});

test("music videos: running shows x of y, done shows counts, errors turn it red", () => {
  const running = buildScanRows(inputs({
    musicVideos: { ...idleMv, state: "running", total: 30, count: 15 },
  }));
  const mv = row(running, "music_videos");
  assert.equal(mv.state, "running");
  assert.equal(mv.result, "15 of 30 files");
  assert.deepEqual(mv.progress, { done: 15, total: 30, percent: 50 });
  assert.equal(mv.disabledReason, "Scanning now.");

  const finished = row(buildScanRows(inputs({
    musicVideos: { ...idleMv, finished_at: "2026-10-11T11:00:00Z", total: 30, count: 30, added: 28, errors: 1 },
  })), "music_videos");
  assert.equal(finished.state, "error");
  assert.equal(finished.result, "28 added, 1 error");
  assert.equal(finished.when, "Finished 1 hour ago");
});

test("completed details append counts to the matching folder result", () => {
  const arr: ArrSyncLike = {
    state: "idle", finished_at: "2026-10-11T11:59:00Z", current_app: null,
    apps: {
      radarr: { state: "done", synced: 12, errors: 0 },
      lidarr: { state: "done", synced: 30, errors: 0 },
    },
    last_error: null,
  };
  const folder = { ...idleFolder, libraries: {
    movies: { state: "done", seen: 20, added: 1 }, music: { state: "done", seen: 840, added: 3 },
  } };
  const rows = buildScanRows(inputs({ apps: { radarr: true, sonarr: false, lidarr: true }, arr, folder }));
  assert.equal(row(rows, "movies").state, "idle");
  assert.equal(row(rows, "movies").result, "20 files seen, 1 added, Radarr details: 12 movies");
  assert.equal(row(rows, "music").result, "840 files seen, 3 added, Lidarr details: 30 artists");
  assert.equal(row(rows, "movies").canStart, true);
});

// -- Scan all -------------------------------------------------------------------
test("Scan all covers exactly the rows that can start", () => {
  const rows = buildScanRows(inputs({
    folders: { movies: 1, tv: 0, music: 1, music_videos: 0 },
  }));
  const plan = scanAllPlan(rows);
  assert.deepEqual(plan.rowIds, ["movies", "music"], "TV and Music videos have no folder");
  assert.deepEqual(plan.libraries, ["movies", "music"]);
  assert.equal(plan.musicVideos, false);
  assert.deepEqual(
    plan.rowIds,
    rows.filter((r) => r.canStart && r.id !== "podcast_feeds").map((r) => r.id),
    "every startable row except Refresh feeds, which has its own button",
  );
});

test("Scan all skips rows that are already running", () => {
  const folder: FolderScanLike = {
    state: "running", finished_at: null, scope: null,
    libraries: { movies: { state: "running", total: 10, seen: 2 } }, last_error: null,
  };
  const musicVideos: MusicVideosLike = { ...idleMv, state: "running", total: 5, count: 1 };
  const rows = buildScanRows(inputs({ folder, musicVideos }));
  assert.deepEqual(scanAllPlan(rows), { rowIds: [], libraries: [], musicVideos: false });
});

test("Scan all with Lidarr set includes Music in the one folder request", () => {
  const rows = buildScanRows(inputs({ apps: { ...NONE, lidarr: true } }));
  const plan = scanAllPlan(rows);
  assert.deepEqual(plan.rowIds, ["movies", "tv", "music", "music_videos", "podcasts"]);
  assert.deepEqual(plan.libraries, ["movies", "tv", "music", "podcasts"]);
  assert.ok(!("arrApps" in plan));
  assert.equal(plan.musicVideos, true);
});

test("Scan all with every app set still includes all folder libraries", () => {
  const rows = buildScanRows(inputs({ apps: { radarr: true, sonarr: true, lidarr: true } }));
  const plan = scanAllPlan(rows);
  assert.deepEqual(plan.libraries, ["movies", "tv", "music", "podcasts"]);
  assert.equal(plan.musicVideos, true);
});

test("Scan all skips a running details row but starts the other folder rows", () => {
  const arr: ArrSyncLike = {
    state: "running", finished_at: null, current_app: "lidarr",
    apps: { lidarr: { state: "running", synced: 0, errors: 0 } }, last_error: null,
  };
  const plan = scanAllPlan(buildScanRows(inputs({ apps: { ...NONE, lidarr: true }, arr })));
  assert.deepEqual(plan.rowIds, ["movies", "tv", "music_videos", "podcasts"]);
  assert.deepEqual(plan.libraries, ["movies", "tv", "podcasts"]);
});

// -- folded line and errors --------------------------------------------------------
test("summary: running needs attention, errors need attention, idle does not", () => {
  assert.deepEqual(scansSummary(buildScanRows(inputs())), { text: "Not scanned yet", attention: false });

  const running: FolderScanLike = {
    state: "running", finished_at: null, scope: ["music"],
    libraries: { music: { state: "running", total: 200, seen: 80 } }, last_error: null,
  };
  assert.deepEqual(scansSummary(buildScanRows(inputs({ folder: running }))), {
    text: "Running: Music 40%", attention: true,
  });

  const failed: FolderScanLike = {
    state: "idle", finished_at: "2026-10-11T11:00:00Z", scope: null,
    libraries: { tv: { state: "failed" }, movies: { state: "done", seen: 1, added: 1 } }, last_error: null,
  };
  assert.deepEqual(scansSummary(buildScanRows(inputs({ folder: failed }))), {
    text: "Needs attention: TV", attention: true,
  });

  const ok: FolderScanLike = {
    state: "idle", finished_at: "2026-10-11T11:00:00Z", scope: null,
    libraries: { movies: { state: "done", seen: 1, added: 1 } }, last_error: null,
  };
  assert.deepEqual(scansSummary(buildScanRows(inputs({ folder: ok }))), { text: "Up to date", attention: false });
});

test("errors: each status's last error once, blanks dropped", () => {
  const folder: FolderScanLike = { ...idleFolder, last_error: "The scan stopped: x" };
  const mv: MusicVideosLike = { ...idleMv, last_error: "The scan stopped: x" };
  const arr: ArrSyncLike = { ...idleArr, last_error: " radarr sync failed: down " };
  assert.deepEqual(scanErrors(inputs({ folder, musicVideos: mv, arr })), [
    "The scan stopped: x", "radarr sync failed: down",
  ]);
  assert.deepEqual(scanErrors(inputs()), []);
});

// -- podcasts ----------------------------------------------------------------------
test("the Podcasts row is a folder scan of the podcasts library, never an *arr sync", () => {
  const podcasts = row(buildScanRows(inputs({ apps: { radarr: true, sonarr: true, lidarr: true } })), "podcasts");
  assert.equal(podcasts.source, "folder scan");
  assert.deepEqual(podcasts.action, { kind: "folder", library: "podcasts" });
  assert.equal(podcasts.canStart, true);
});

test("the Podcasts row is off, with a reason, when there is no podcasts folder", () => {
  const rows = buildScanRows(inputs({ folders: { movies: 1, tv: 1, music: 1, music_videos: 1, podcasts: 0 } }));
  const podcasts = row(rows, "podcasts");
  assert.equal(podcasts.canStart, false);
  assert.equal(podcasts.disabledReason, "Add a Podcasts folder under Library folders first.");
});

test("the Podcasts row follows the folder scan: running, counts, errors", () => {
  const running: FolderScanLike = {
    state: "running", finished_at: null, scope: ["podcasts"],
    libraries: { podcasts: { state: "running", total: 40, seen: 10 } }, last_error: null,
  };
  const r = row(buildScanRows(inputs({ folder: running })), "podcasts");
  assert.equal(r.state, "running");
  assert.equal(r.result, "10 of 40 files");
  assert.deepEqual(r.progress, { done: 10, total: 40, percent: 25 });

  const done: FolderScanLike = {
    state: "idle", finished_at: "2026-10-11T11:55:00Z", scope: null,
    libraries: { podcasts: { state: "done", seen: 12, added: 12 } }, last_error: null,
  };
  assert.equal(row(buildScanRows(inputs({ folder: done })), "podcasts").result, "12 files seen, 12 added");
});

test("the Podcast feeds row refreshes feeds with its own button and says what it found", () => {
  const never = row(buildScanRows(inputs()), "podcast_feeds");
  assert.equal(never.source, "feed refresh");
  assert.deepEqual(never.action, { kind: "podcast_refresh" });
  assert.equal(never.state, "never");
  assert.equal(never.result, "Not refreshed yet");
  assert.equal(never.canStart, true);

  const running = row(buildScanRows(inputs({
    podcastRefresh: { ...idlePodcasts, state: "running", total: 8, count: 2 },
  })), "podcast_feeds");
  assert.equal(running.state, "running");
  assert.equal(running.result, "2 of 8 shows");
  assert.deepEqual(running.progress, { done: 2, total: 8, percent: 25 });
  assert.equal(running.canStart, false);
  assert.equal(running.disabledReason, "Refreshing now.");

  const done = row(buildScanRows(inputs({
    podcastRefresh: { ...idlePodcasts, finished_at: "2026-10-11T11:00:00Z", total: 8, count: 8, added: 5, errors: 1 },
  })), "podcast_feeds");
  assert.equal(done.state, "error");
  assert.equal(done.result, "5 new episodes, 1 error");
  assert.equal(done.when, "Finished 1 hour ago");
  const one = row(buildScanRows(inputs({
    podcastRefresh: { ...idlePodcasts, finished_at: "2026-10-11T11:00:00Z", added: 1 },
  })), "podcast_feeds");
  assert.equal(one.state, "idle");
  assert.equal(one.result, "1 new episode");
});

test("Scan all does not refresh podcast feeds; that has its own button", () => {
  const plan = scanAllPlan(buildScanRows(inputs()));
  assert.ok(!plan.rowIds.includes("podcast_feeds" as never));
  assert.ok(plan.rowIds.includes("podcasts"));
  assert.ok(plan.libraries.includes("podcasts"));
});

test("a podcast refresh error shows under the list", () => {
  assert.deepEqual(scanErrors(inputs({
    podcastRefresh: { ...idlePodcasts, last_error: "The last scan was interrupted" },
  })), ["The last scan was interrupted"]);
});


// -- *arr sync progress (B1) --------------------------------------------------
const ALL_APPS = { radarr: true, sonarr: true, lidarr: true };
const NOW = Date.parse("2026-10-11T12:00:00Z");

function runningRadarr(entry: object, over: Partial<ArrSyncLike> = {}): ArrSyncLike {
  return {
    state: "running", finished_at: null, current_app: "radarr",
    apps: { radarr: { state: "running", synced: 1240, errors: 1, ...entry } }, last_error: null, ...over,
  };
}

test("a running details stage shows progress without reporting file availability", () => {
  const arr = runningRadarr({
    done: 1240, total: 2707, ready: 1200, missing: 3, refused: 2, updated_at: "2026-10-11T11:59:58Z",
  });
  const movies = row(buildScanRows(inputs({ apps: ALL_APPS, arr })), "movies");
  assert.equal(movies.state, "running");
  assert.deepEqual(movies.progress, { done: 1240, total: 2707, percent: 46 });
  assert.equal(movies.result, "Getting Radarr details: 1,240 of 2,707 movies");
});

test("a running *arr row with no counts to report shows only done of total", () => {
  const arr = runningRadarr({ done: 50, total: 60, errors: 0, missing: 0, refused: 0, updated_at: "2026-10-11T11:59:58Z" });
  const movies = row(buildScanRows(inputs({ apps: ALL_APPS, arr })), "movies");
  assert.equal(movies.result, "Getting Radarr details: 50 of 60 movies");
  assert.equal(movies.progress?.percent, 83);
});

test("finished details keep errors and refusals, not app-reported missing files", () => {
  const arr: ArrSyncLike = {
    state: "idle", finished_at: "2026-10-11T11:30:00Z", current_app: null,
    apps: { radarr: { state: "done", synced: 2707, errors: 3, done: 2707, total: 2707, ready: 40, missing: 2662, refused: 2 } },
    last_error: null,
  };
  const movies = row(buildScanRows(inputs({ apps: ALL_APPS, arr })), "movies");
  assert.equal(movies.state, "error", "errors make the row need attention, as before");
  assert.equal(movies.result, "Radarr details: 2,707 movies, 3 details errors, 2 refused");
  assert.equal(movies.progress, null);
});

test("a real details failure is red and exposes the backend error", () => {
  const arr: ArrSyncLike = {
    state: "idle", finished_at: "2026-10-11T11:30:00Z", current_app: null,
    apps: { radarr: { state: "failed", synced: 25, errors: 1, done: 25, total: 60, missing: 0, refused: 0 } },
    last_error: "radarr sync failed: boom",
  };
  const movies = row(buildScanRows(inputs({ apps: ALL_APPS, arr })), "movies");
  assert.equal(movies.state, "error");
  assert.equal(movies.result, "Radarr details failed");
  assert.deepEqual(scanErrors(inputs({ apps: ALL_APPS, arr })), ["radarr sync failed: boom"]);
});

test("a sync with no change for 5 minutes says so instead of Syncing (B1.5)", () => {
  const stamp = (msAgo: number) => new Date(NOW - msAgo).toISOString();
  const at = (msAgo: number) =>
    row(buildScanRows(inputs({ apps: ALL_APPS, arr: runningRadarr({ done: 10, total: 60, updated_at: stamp(msAgo) }) })), "movies");

  const fresh = at(ARR_STALE_MS - 1000);
  assert.equal(fresh.result, "Getting Radarr details: 10 of 60 movies");

  const stuck = at(ARR_STALE_MS);
  assert.equal(stuck.result, `Getting Radarr details: No progress since ${clockTime(stamp(ARR_STALE_MS))}`);
  assert.equal(stuck.state, "running", "it is still running, just not moving");

  // An older backend sends no updated_at: never called stuck.
  const old = row(
    buildScanRows(inputs({ apps: ALL_APPS, arr: runningRadarr({ done: 0, total: 0 }) })),
    "movies",
  );
  assert.equal(old.result, "Getting Radarr details");
});

test("old details status cannot override the folder scan's missing count or hint", () => {
  const entry = {
    state: "done", synced: 2707, errors: 0, done: 2707, total: 2707, ready: 45, missing: 2662, refused: 0,
    missing_drive: "N:", missing_drive_count: 2662,
  };
  const arr: ArrSyncLike = { state: "idle", finished_at: "2026-10-11T11:30:00Z", current_app: null, apps: { radarr: entry }, last_error: null };
  const folder = { ...idleFolder, libraries: { movies: { state: "done", seen: 50, missing: 1 } } };
  const movies = row(buildScanRows(inputs({ apps: ALL_APPS, arr, folder })), "movies");
  assert.equal(movies.result, "50 files seen, 0 added, 1 missing, Radarr details: 2,707 movies");
  assert.deepEqual(movies.hint, {
    text: "1 file is missing on disk.",
    linkLabel: "See missing files",
    href: MISSING_FILES_HREF,
  });
});

// -- 1.0.18 review: "needs attention" says what the errors are ---------------
test("a folder row carries its per-file errors and how many were not listed", () => {
  const folder: FolderScanLike = {
    ...idleFolder, finished_at: "2026-10-11T11:51:00Z",
    libraries: {
      movies: {
        state: "done", seen: 2686, added: 0, errors: 2,
        error_items: [{ path: "\\\\nas\\Movies\\Bad.mkv", reason: "ffprobe could not read the file" }],
      },
      music: { state: "done", seen: 160481, added: 0, missing: 202, errors: 50 },
    },
  };
  const rows = buildScanRows(inputs({ folder }));
  const movies = row(rows, "movies");
  assert.equal(movies.state, "error");
  assert.equal(movies.errorItems.length, 1);
  assert.equal(movies.errorItems[0].reason, "ffprobe could not read the file");
  assert.equal(movies.errorsUnlisted, 1);
  const music = row(rows, "music");
  assert.deepEqual(music.errorItems, []);
  assert.equal(music.errorsUnlisted, 50, "a status from before the list existed lists none");
});

test("a row with missing files links to Library health's missing view", () => {
  const folder: FolderScanLike = {
    ...idleFolder, finished_at: "2026-10-11T11:51:00Z",
    libraries: { music: { state: "done", seen: 10, added: 0, missing: 202, errors: 0 } },
  };
  const hint = row(buildScanRows(inputs({ folder })), "music").hint;
  assert.ok(hint);
  assert.equal(hint.href, MISSING_FILES_HREF);
  assert.equal(MISSING_FILES_HREF, "/admin/library-health?view=missing");
  assert.match(hint.text, /202 files are missing/);
  assert.equal(row(buildScanRows(inputs({ folder })), "movies").hint, null);
});

test("a per-root empty-scan brake warns in the Scans row", () => {
  const warning = "Found 0 of 20 known files under D:\\Movies; not marking the rest missing. Check the folder is mounted.";
  const folder: FolderScanLike = {
    ...idleFolder, finished_at: "2026-10-11T11:51:00Z",
    libraries: { movies: { state: "done", seen: 0, added: 0, missing: 0, errors: 0, warnings: [warning] } },
  };
  const movies = row(buildScanRows(inputs({ folder })), "movies");
  assert.equal(movies.state, "warning");
  assert.equal(movies.hint?.text, warning);
  assert.equal(movies.hint?.href, "/admin/library-health#protected-roots");
});

test("a previous pass's app warning is not attributed to a fresh folder result", () => {
  const folder = { ...idleFolder, started_at: "2026-10-11T11:58:00Z", scope: ["music"], libraries: {
    music: { state: "done", seen: 840, added: 3 }, tv: { state: "done", seen: 20 },
  } };
  const arr: ArrSyncLike = { state: "idle", finished_at: "2026-10-11T11:56:00Z", last_error: null, apps: {
    lidarr: { state: "unreachable", updated_at: "2026-10-11T11:55:00Z" },
    sonarr: { state: "rejected", updated_at: "2026-10-11T11:55:00Z" },
  } };
  const rows = buildScanRows(inputs({ apps: ALL_APPS, folder, arr }));
  assert.equal(row(rows, "music").state, "idle");
  assert.equal(row(rows, "music").result, "840 files seen, 3 added");
  assert.equal(row(rows, "tv").state, "warning", "the new pass did not scan TV");
});

test("unreachable and rejected details warn without hiding the folder counts or raising attention", () => {
  const folder = { ...idleFolder, libraries: { music: { state: "done", seen: 840, added: 3 } } };
  for (const [state, warning] of [
    ["unreachable", "Folder scan done; Lidarr unreachable, details skipped."],
    ["rejected", "Folder scan done; Lidarr rejected the API key, details skipped."],
    ["unreachable", "Folder scan done; Lidarr stopped answering after 120 of 840 artists, the rest of its details were skipped."],
  ]) {
    const src = inputs({ folder, apps: ALL_APPS, arr: { ...idleArr, apps: { lidarr: { state, warning } } } });
    const rows = buildScanRows(src);
    assert.equal(row(rows, "music").state, "warning");
    assert.equal(row(rows, "music").result, `${warning} 840 files seen, 3 added`);
    assert.deepEqual(scansSummary(rows), { text: "Up to date (1 warning)", attention: false });
    assert.deepEqual(scanErrors(src), []);
  }
});

test("?show= picks a row to open, anything else picks none", () => {
  assert.equal(scanRowHref("music"), "/admin/scans?show=music");
  assert.equal(shownRowFromSearch("?show=music"), "music");
  assert.equal(shownRowFromSearch("show=movies"), "movies");
  assert.equal(shownRowFromSearch("?show=nope"), null);
  assert.equal(shownRowFromSearch(""), null);
});

// -- warnings by kind (the folder scan) ---------------------------------------
const BRAKE_LINE = "Found 0 of 20 known files under D:\\Movies; not marking the rest missing. Check the folder is mounted.";
const SHARED_LINE = "series 'Some Show' (1) has files in 2 libraries (Library A, Library B); it stays one row";

test("only a brake warning points at the protected folders; a shared parent is listed on its own", () => {
  const folder: FolderScanLike = { ...idleFolder, libraries: { movies: {
    state: "done", seen: 0, warnings: [BRAKE_LINE, SHARED_LINE],
    warning_items: [{ kind: "brake", text: BRAKE_LINE }, { kind: "shared", text: SHARED_LINE }],
  } } };
  const movies = row(buildScanRows(inputs({ folder })), "movies");
  assert.equal(movies.state, "warning");
  assert.equal(movies.hint?.text, BRAKE_LINE, "the shared-parent line is not in the brake paragraph");
  assert.equal(movies.hint?.href, "/admin/library-health#protected-roots");
  assert.deepEqual(movies.otherWarnings, [{ kind: "shared", text: SHARED_LINE }]);
});

test("a scan with only shared-parent or alias warnings warns, links to no protected folder, and keeps the missing hint", () => {
  const folder: FolderScanLike = { ...idleFolder, libraries: { tv: {
    state: "done", seen: 5, missing: 2, warnings: [SHARED_LINE],
    warning_items: [{ kind: "shared", text: SHARED_LINE }],
  } } };
  const tv = row(buildScanRows(inputs({ folder })), "tv");
  assert.equal(tv.state, "warning");
  assert.equal(tv.hint?.href, MISSING_FILES_HREF);
  assert.equal(tv.otherWarnings.length, 1);
});

test("a status from before warning kinds existed reads every line as a protected-folder warning, as it did", () => {
  const folder: FolderScanLike = { ...idleFolder, libraries: { movies: { state: "done", seen: 0, warnings: [BRAKE_LINE] } } };
  const movies = row(buildScanRows(inputs({ folder })), "movies");
  assert.equal(movies.hint?.text, BRAKE_LINE);
  assert.deepEqual(movies.otherWarnings, []);
});

// -- *arr records left alone ---------------------------------------------------
function withLeftAlone(left: { deferred: number; refused: number; alias: number; total: number }, over: Partial<ArrSyncLike> = {}) {
  const folder: FolderScanLike = { ...idleFolder, libraries: { movies: { state: "done", seen: 4, added: 1 } } };
  const arr: ArrSyncLike = { ...idleArr, finished_at: "2026-10-11T11:55:00Z", apps: {
    radarr: { state: "done", synced: 4, updated_at: "2026-10-11T11:55:00Z", left_alone: left },
  }, ...over };
  return inputs({ apps: { ...NONE, radarr: true }, folder, arr });
}

test("records an *arr app left alone make the row warn and name each kind", () => {
  const movies = row(buildScanRows(withLeftAlone({ deferred: 2, refused: 1, alias: 0, total: 3 })), "movies");
  assert.equal(movies.state, "warning");
  assert.deepEqual(movies.leftAlone, {
    app: "radarr", total: 3, counts: { deferred: 2, refused: 1, alias: 0, total: 3 },
    summary: "Radarr left 3 records alone: 2 deferred (library not identified), 1 refused.",
  });
});

test("one record, and an alias, read naturally; none shows nothing and does not warn", () => {
  const one = row(buildScanRows(withLeftAlone({ deferred: 0, refused: 0, alias: 1, total: 1 })), "movies");
  assert.equal(one.leftAlone?.summary, "Radarr left 1 record alone: 1 merge alias not used.");
  const none = row(buildScanRows(withLeftAlone({ deferred: 0, refused: 0, alias: 0, total: 0 })), "movies");
  assert.equal(none.leftAlone, null);
  assert.equal(none.state, "idle");
});

test("left-alone records are not shown on a row that is running, on a library with no app, or from an older pass", () => {
  const running = withLeftAlone({ deferred: 1, refused: 0, alias: 0, total: 1 }, { state: "running" });
  assert.equal(row(buildScanRows({ ...running, folder: { ...idleFolder, state: "running", libraries: { movies: { state: "running" } } } }), "movies").leftAlone, null);
  assert.equal(row(buildScanRows(withLeftAlone({ deferred: 1, refused: 0, alias: 0, total: 1 })), "tv").leftAlone, null);
  const noApp = { ...withLeftAlone({ deferred: 1, refused: 0, alias: 0, total: 1 }), apps: NONE };
  assert.equal(row(buildScanRows(noApp), "movies").leftAlone, null);
  const older = withLeftAlone({ deferred: 1, refused: 0, alias: 0, total: 1 });
  older.folder = { ...idleFolder, started_at: "2026-10-11T11:58:00Z", libraries: { movies: { state: "done", seen: 4 } } };
  assert.equal(row(buildScanRows(older), "movies").leftAlone, null, "the new folder pass came after that details result");
});

test("an unreachable app keeps showing its last left-alone count next to the warning", () => {
  const folder: FolderScanLike = { ...idleFolder, libraries: { movies: { state: "done", seen: 4 } } };
  const arr: ArrSyncLike = { ...idleArr, finished_at: "2026-10-11T11:55:00Z", apps: { radarr: {
    state: "unreachable", warning: "Folder scan done; Radarr unreachable, details skipped.",
    left_alone: { deferred: 1, refused: 0, alias: 0, total: 1 },
  } } };
  const movies = row(buildScanRows(inputs({ apps: { ...NONE, radarr: true }, folder, arr })), "movies");
  assert.equal(movies.state, "warning");
  assert.equal(movies.leftAlone?.total, 1);
});

test("a left-alone item shows its kind, name, *arr id and every path that did not map", () => {
  const lines = leftAloneItemText({
    app: "radarr", kind: "deferred", item: "movie", arr_id: 5, name: "Heat",
    paths: ["N:\\\\NewMovies\\\\Heat (1995)", "N:\\\\NewMovies"], why: "deferred: its library cannot be identified",
  });
  assert.deepEqual(lines, {
    title: "Heat",
    meta: "Deferred · movie · Radarr id 5",
    paths: ["N:\\\\NewMovies\\\\Heat (1995)", "N:\\\\NewMovies"],
    why: "No library folder holds the path above, so nothing was matched or changed.",
  });
  assert.equal(leftAloneItemText({ app: "radarr", kind: "deferred", item: "movie", arr_id: 6, name: "Ronin", paths: [], why: "x" }).why,
    "The app reported no path, so no library could be chosen and nothing was matched or changed.");
  assert.equal(leftAloneItemText({ app: "radarr", kind: "refused", item: "movie", arr_id: 7, name: "Heat", paths: [], why: "candidates disagree on tmdb_id" }).why,
    "candidates disagree on tmdb_id", "a refusal keeps the backend's own reason");
  const bare = leftAloneItemText({ app: "lidarr", kind: "alias", item: "artist", arr_id: null, name: null, paths: [], why: "x" });
  assert.equal(bare.title, "(no name)");
  assert.equal(bare.meta, "Merge alias not used · artist · Lidarr");
  assert.deepEqual(bare.paths, []);
});

test("the list's footer says how many are not in the list", () => {
  assert.equal(leftAloneFooter({ total: 1200, omitted: 200, offset: 0, limit: 50, items: new Array(50) }), "Showing 1–50 of 1,000 listed. 200 more are not in the list; the server log has every one.");
  assert.equal(leftAloneFooter({ total: 3, omitted: 0, offset: 0, limit: 50, items: new Array(3) }), "Showing 1–3 of 3.");
  assert.equal(leftAloneFooter({ total: 0, omitted: 0, offset: 0, limit: 50, items: [] }), "Nothing was left alone in the last pass.");
});
