// Admin > Scans: the rows of the one progress list, built from the statuses the
// page polls. Pure, so node:test covers it (scans-rows.test.ts); it imports
// nothing at run time, like admin-sections.ts.
//
// Rows, always in this order: Movies, TV, Music, Music videos, Podcasts, Podcast
// feeds.
//
// - Movies, TV and Music always scan their folders. A configured *arr app
//   adds details, using the same row for its progress and result.
// - Music videos are always a folder walk of their own.
//
// - Podcasts are a folder scan of the podcasts library (no *arr app owns them).
//   "Podcast feeds" is a different job: it refreshes the feeds of the shows people
//   follow. It has its own button (Refresh feeds) and is not part of Scan all,
//   because it is not a scan of anything on disk.


export type ScanRowId =
  | "movies" | "tv" | "music" | "music_videos" | "podcasts" | "podcast_feeds" | "bulk" | "organizer";

/** Shape of GET /api/admin/library/organizer/journals?active=true. */
export type OrganizerJobLike = {
  state: string;
  library_id: string | null;
  action: string | null;
  done: number;
  total: number;
  errors: number;
  started_at: string | null;
};

/** Shape of GET /api/admin/library/bulk-action. */
export type BulkJobLike = {
  state: string;
  action: string | null;
  kind: string | null;
  total: number;
  done: number;
  errors: number;
  started_at: string | null;
  finished_at: string | null;
};
export type ScanRowState = "idle" | "running" | "warning" | "error" | "never";
export type ArrApp = "radarr" | "sonarr" | "lidarr";
export type ArrApps = Record<ArrApp, boolean>;
export type FolderLibraryId = "movies" | "tv" | "music" | "podcasts";

/** One per-file error a scan kept: the file and a short reason ("" path when
 *  the whole library failed). */
export type ScanErrorItemLike = { path: string; reason: string };

/** One line of a folder scan's report and what it is about: `brake` (a root with too few known
 *  files, nothing marked missing there), `shared` (a series, artist or album with files in two
 *  libraries), `alias` (a merge alias that was not used), `other` (anything unlabelled). */
export type WarningItem = { kind: string; text: string };

export type FolderLibraryLike = {
  state: string;
  total?: number;
  seen?: number;
  added?: number;
  missing?: number;
  errors?: number;
  warnings?: string[];
  /** The same lines with their kind. Missing from a status written before the kinds existed. */
  warning_items?: WarningItem[];
  /** The first 50 per-file errors. Missing from a status written before 1.0.19. */
  error_items?: ScanErrorItemLike[];
};

/** GET /api/admin/library/scan (the folder scan). */
export type FirstPassReports = Partial<Record<"movies" | "tv" | "music", {
  matched: number; kept: number; missing: number; new: number; duplicates: number; unavailable: number;
}>>;

export type FolderScanLike = {
  first_pass_reports?: FirstPassReports;
  state: string;
  started_at?: string | null;
  finished_at: string | null;
  scope?: string[] | null;
  libraries: Record<string, FolderLibraryLike>;
  last_error: string | null;
};

/** GET /api/library/music-videos/scan. */
export type MusicVideosLike = {
  state: string;
  finished_at: string | null;
  total: number;
  count: number;
  added: number;
  missing: number;
  errors: number;
  last_error: string | null;
};

/** One app's entry in GET /api/admin/library/arr-sync. `done` is the items saved
 *  so far out of `total` (known up front); `updated_at` is when the backend last
 *  wrote the entry. The progress fields are missing from an older backend. */
/** What an app's last full pass left alone, by kind (GET /api/admin/library/arr-sync, per app). */
export type LeftAloneCounts = { deferred: number; refused: number; alias: number; total: number };

/** One record from GET /api/admin/library/arr-sync/left-alone. */
export type LeftAloneItem = {
  app: string;
  kind: "deferred" | "refused" | "alias" | string;
  item: string | null;
  arr_id: number | string | null;
  name: string | null;
  /** The paths the app reported; for a deferred record, the ones no library folder or root mapping covers. */
  paths: string[];
  why: string;
};

export type LeftAlonePage = {
  app: string;
  at: string | null;
  counts: Omit<LeftAloneCounts, "total">;
  total: number;
  omitted: number;
  limit: number;
  offset: number;
  items: LeftAloneItem[];
};

export type ArrAppStatusLike = {
  state: string;
  left_alone?: LeftAloneCounts;
  synced?: number;
  errors?: number;
  done?: number;
  total?: number;
  ready?: number;
  missing?: number;
  refused?: number;
  updated_at?: string;
  warning?: string;
};

/** GET /api/admin/library/arr-sync. */
export type ArrSyncLike = {
  state: string;
  finished_at: string | null;
  current_app?: string | null;
  apps: Record<string, ArrAppStatusLike>;
  last_error: string | null;
};

/** GET /api/admin/podcasts/refresh. */
export type PodcastRefreshLike = {
  state: string;
  finished_at: string | null;
  total: number;
  count: number;
  added: number;
  errors: number;
  last_error: string | null;
};

export type ScanInputs = {
  /** Which *arr apps have a key. null until known. */
  apps: ArrApps | null;
  /** Folders saved per library (movies, tv, music, music_videos). null until known. */
  folders: Record<string, number> | null;
  folder: FolderScanLike | null;
  musicVideos: MusicVideosLike | null;
  arr: ArrSyncLike | null;
  /** The podcast feed refresh. null / missing until known. */
  podcastRefresh?: PodcastRefreshLike | null;
  now?: number;
};

export type ScanAction =
  | { kind: "folder"; library: FolderLibraryId }
  | { kind: "music_videos" }
  | { kind: "podcast_refresh" };

export type ScanRow = {
  id: ScanRowId;
  label: string;
  /** What runs when the button is pressed. */
  source: string;
  state: ScanRowState;
  /** Only while running with a known total. */
  progress: { done: number; total: number; percent: number } | null;
  /** The counts, or what is happening now. */
  result: string;
  /** "Finished 5 minutes ago", or "". */
  when: string;
  canStart: boolean;
  /** Why the button is off; null when it is on. */
  disabledReason: string | null;
  action: ScanAction;
  /** A line under the row that says why files are missing and where to fix it. */
  hint: ScanHint | null;
  firstPassHint?: string;
  /** Scan warnings that are not about a protected folder (a shared parent, a merge alias not used),
   *  listed under the row; [] for none. The protected-folder lines are in `hint`. */
  otherWarnings: WarningItem[];
  /** Records this row's *arr app left alone in its last full pass; null when none or not shown. */
  leftAlone: LeftAloneSummary | null;
  /** The per-file errors behind the error count (the first 50); [] for none. */
  errorItems: ScanErrorItemLike[];
  /** The row counts errors the status did not list (a scan from before the
   *  list existed, or more than 50): how many are not shown. */
  errorsUnlisted: number;
};

/** Library health's missing-files view. */
export const MISSING_FILES_HREF = "/admin/library-health?view=missing";

/** "/admin/scans?show=music": the Scans page with that row's error list open. */
export function scanRowHref(id: ScanRowId): string {
  return `/admin/scans?show=${id}`;
}

/** Which row's error list the URL asks to open (`?show=<row id>`), or null. */
export function shownRowFromSearch(search: string): ScanRowId | null {
  const value = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search).get("show");
  const ids: ScanRowId[] = ["movies", "tv", "music", "music_videos", "podcasts", "podcast_feeds"];
  return ids.find((id) => id === value) ?? null;
}

function missingHint(missing: number): ScanHint | null {
  if (!missing) return null;
  return {
    text: `${plural(missing, "file is", "files are")} missing on disk.`,
    linkLabel: "See missing files",
    href: MISSING_FILES_HREF,
  };
}

export type ScanHint = { text: string; linkLabel: string; href: string };

export type LeftAloneSummary = { app: ArrApp; total: number; counts: LeftAloneCounts; summary: string };

/** "Radarr left 3 records alone: 2 deferred (library not identified), 1 refused." */
function leftAloneSummary(app: ArrApp, counts: LeftAloneCounts): LeftAloneSummary | null {
  const total = counts.total ?? 0;
  if (!total) return null;
  const parts: string[] = [];
  if (counts.deferred) parts.push(`${counts.deferred} deferred (library not identified)`);
  if (counts.refused) parts.push(`${counts.refused} refused`);
  if (counts.alias) parts.push(`${counts.alias} merge ${counts.alias === 1 ? "alias" : "aliases"} not used`);
  return {
    app, total, counts,
    summary: `${APP_LABEL[app]} left ${plural(total, "record", "records")} alone: ${parts.join(", ")}.`,
  };
}

const LEFT_ALONE_KIND_LABEL: Record<string, string> = {
  deferred: "Deferred", refused: "Refused", alias: "Merge alias not used",
};

/** What one left-alone record shows: a title, a meta line, every path, and the reason. */
export function leftAloneItemText(item: LeftAloneItem): { title: string; meta: string; paths: string[]; why: string } {
  const app = APP_LABEL[item.app as ArrApp] ?? item.app;
  const meta = [
    LEFT_ALONE_KIND_LABEL[item.kind] ?? item.kind,
    item.item ?? "",
    item.arr_id === null || item.arr_id === undefined ? app : `${app} id ${item.arr_id}`,
  ].filter(Boolean).join(" · ");
  // A deferred record's own reason repeats its paths and points at a root mapping that has no screen; say the
  // useful part once.
  const why = item.kind === "deferred"
    ? (item.paths?.length ? "No library folder holds the path above, so nothing was matched or changed."
      : "The app reported no path, so no library could be chosen and nothing was matched or changed.")
    : item.why;
  return { title: item.name || "(no name)", meta, paths: item.paths ?? [], why };
}

/** The line under a page of the list: where it is, and how many the list does not hold (it is capped). */
export function leftAloneFooter(page: Pick<LeftAlonePage, "total" | "omitted" | "offset" | "limit" | "items">): string {
  const listed = Math.max(0, page.total - page.omitted);
  if (page.total === 0) return "Nothing was left alone in the last pass.";
  const shown = page.items.length > 0
    ? `Showing ${count(page.offset + 1)}–${count(page.offset + page.items.length)} of ${count(listed)}${page.omitted ? " listed" : ""}.`
    : "No records on this page.";
  return page.omitted
    ? `${shown} ${count(page.omitted)} more are not in the list; the server log has every one.`
    : shown;
}

const APP_LABEL: Record<ArrApp, string> = { radarr: "Radarr", sonarr: "Sonarr", lidarr: "Lidarr" };
const APP_NOUN: Record<ArrApp, string> = { radarr: "movies", sonarr: "series", lidarr: "artists" };

const CHECKING = "Still checking.";

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

function percentOf(done: number, total: number): number {
  if (!total || total <= 0) return 0;
  return Math.min(100, Math.max(0, Math.round((done / total) * 100)));
}

// Same wording as library-scan.ts; kept here so this file stays a leaf.
function ago(iso: string, now: number): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "a while ago";
  const minutes = Math.floor(Math.max(0, now - t) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return minutes === 1 ? "1 minute ago" : `${minutes} minutes ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return hours === 1 ? "1 hour ago" : `${hours} hours ago`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "1 day ago" : `${days} days ago`;
}

function whenText(finishedAt: string | null, now: number): string {
  return finishedAt ? `Finished ${ago(finishedAt, now)}` : "";
}

function failedState(state: string | undefined): boolean {
  return state === "failed" || state === "interrupted";
}

function countsLine(seen: number, added: number, missing: number, errors: number): string {
  const parts = [`${plural(seen, "file", "files")} seen`, `${added} added`];
  if (missing) parts.push(`${missing} missing`);
  if (errors) parts.push(plural(errors, "error", "errors"));
  return parts.join(", ");
}

// ---------------------------------------------------------------------------
// One folder library, plus its optional details stage
// ---------------------------------------------------------------------------
function folderRow(id: FolderLibraryId, label: string, inputs: ScanInputs, app?: ArrApp): ScanRow {
  const { folder, folders, arr } = inputs;
  const now = inputs.now ?? Date.now();
  const lib = folder?.libraries[id];
  const folderRunning = folder?.state === "running";
  const folderCount = folders?.[id] ?? 0;
  const inScope = folderCount > 0 && (!folder?.scope || folder.scope.includes(id));

  const folderActive = folderRunning && inScope && (!lib || lib.state === "running" || lib.state === "queued");
  const lastDetail = app ? arr?.apps[app] : undefined;
  // Scoped passes retain other libraries' status. Only hide an older detail
  // result when this library is in the latest folder pass.
  const detailTime = lastDetail?.updated_at ?? (arr?.state === "idle" ? arr.finished_at : null);
  const entry = inScope && folder?.started_at && detailTime && Date.parse(detailTime) < Date.parse(folder.started_at)
    ? undefined : lastDetail;
  const detailsActive = arr?.state === "running" && (entry?.state === "running" || entry?.state === "queued");
  const warning = entry?.state === "unreachable" || entry?.state === "rejected";
  const folderFailed = failedState(lib?.state);
  const detailsFailed = failedState(entry?.state);
  const folderDone = lib?.state === "done";
  // A status from before the kinds existed has only `warnings`: every line was read as a protected-folder one.
  const warningItems: WarningItem[] = lib?.warning_items
    ?? (lib?.warnings ?? []).filter(Boolean).map((text) => ({ kind: "brake", text }));
  const folderWarnings = warningItems.filter((w) => w.kind === "brake" && w.text).map((w) => w.text);
  const otherWarnings = warningItems.filter((w) => w.kind !== "brake" && w.text);
  // Records the app left alone: shown for the pass this row's folder result belongs to, never while it runs.
  const leftAlone = !(folderActive || detailsActive) && app && entry?.left_alone
    ? leftAloneSummary(app, entry.left_alone) : null;
  const seen = lib?.seen ?? 0;
  const folderCounts = folderDone ? countsLine(seen, lib.added ?? 0, lib.missing ?? 0, lib.errors ?? 0) : "";

  let state: ScanRowState = "never";
  let progress: ScanRow["progress"] = null;
  let result = "Not scanned yet";
  if (folderActive || detailsActive) {
    state = "running";
    result = "Waiting its turn";
    if (folderActive && lib?.state === "running") {
      const total = lib.total ?? 0;
      if (total > 0) progress = { done: seen, total, percent: percentOf(seen, total) };
      const files = progress ? `${count(seen)} of ${count(total)} files` : `${plural(seen, "file", "files")} seen`;
      result = id === "podcasts" ? files : `Scanning folders: ${files}`;
    } else if (!folderActive && app && entry?.state === "running") {
      const total = entry.total ?? 0;
      const done = entry.done ?? 0;
      if (total > 0) progress = { done, total, percent: percentOf(done, total) };
      const label = `Getting ${APP_LABEL[app]} details`;
      result = entry.updated_at && isStale(entry.updated_at, now)
        ? `${label}: No progress since ${clockTime(entry.updated_at)}`
        : progress ? `${label}: ${count(done)} of ${count(total)} ${APP_NOUN[app]}` : label;
    }
  } else if (folderFailed) {
    state = "error";
    result = lib?.state === "interrupted" ? "Interrupted" : "Failed";
  } else {
    if (detailsFailed || (lib?.errors ?? 0) > 0 || (!warning && (entry?.errors ?? 0) > 0)) state = "error";
    else if (warning || folderWarnings.length > 0 || otherWarnings.length > 0 || leftAlone) state = "warning";
    else if (folderDone || entry?.state === "done") state = "idle";

    if (folderCounts) result = folderCounts;
    if (app && detailsFailed) {
      const detail = `${APP_LABEL[app]} details ${entry?.state === "interrupted" ? "interrupted" : "failed"}`;
      result = folderCounts ? `${detail}. ${folderCounts}` : detail;
    } else if (app && warning) {
      const detail = entry?.warning ?? (entry?.state === "rejected"
        ? `${APP_LABEL[app]} rejected the API key, details skipped.`
        : `${APP_LABEL[app]} unreachable, details skipped.`);
      result = folderCounts ? `${detail} ${folderCounts}` : detail;
    } else if (app && entry?.state === "done") {
      const detail = `${APP_LABEL[app]} details: ${count(entry.synced ?? 0)} ${APP_NOUN[app]}${arrCountsTail(entry)}`;
      result = folderCounts ? `${folderCounts}, ${detail}` : detail;
    }
  }

  let disabledReason: string | null = null;
  if (!folders || !folder) disabledReason = CHECKING;
  else if (state === "running") disabledReason = "Scanning now.";
  else if (folderRunning) disabledReason = "A folder scan is already running.";
  else if (folderCount === 0) disabledReason = `Add a ${label} folder under Library folders first.`;

  const first = id !== "podcasts" ? folder?.first_pass_reports?.[id] : undefined;
  const firstPassHint = first && [
    `${count(first.matched)} matched by path`, `${count(first.kept)} kept on disk`,
    `${count(first.missing)} not found`, `${count(first.new)} new`,
    plural(first.duplicates, "fold candidate", "fold candidates"),
    ...(first.unavailable ? [`${count(first.unavailable)} on unavailable folders`] : []),
  ].join(", ");
  return {
    id, label, source: app ? `folder scan + ${APP_LABEL[app]} details` : "folder scan", state, progress, result,
    when: state === "running" ? "" : whenText(lib ? folder?.finished_at ?? null : entry ? arr?.finished_at ?? null : null, now),
    canStart: disabledReason === null, disabledReason,
    action: { kind: "folder", library: id },
    firstPassHint: firstPassHint ? `First scan: ${firstPassHint}.` : undefined,
    hint: folderWarnings.length
      ? { text: folderWarnings.join(" "), linkLabel: "See protected library folders", href: "/admin/library-health#protected-roots" }
      : state === "running" ? null : missingHint(lib?.missing ?? 0),
    otherWarnings: state === "running" ? [] : otherWarnings,
    leftAlone,
    errorItems: lib?.error_items ?? [],
    errorsUnlisted: Math.max(0, (lib?.errors ?? 0) - (lib?.error_items?.length ?? 0)),
  };
}

// ---------------------------------------------------------------------------
// Details stage progress
// ---------------------------------------------------------------------------
/** A running app that has not written its progress for this long is shown as
 *  stuck ("No progress since 10:42") instead of "Syncing". The backend writes at
 *  least every 5 seconds while an app runs. */
export const ARR_STALE_MS = 5 * 60 * 1000;

function isStale(updatedAt: string | undefined, now: number): boolean {
  if (!updatedAt) return false;
  const t = Date.parse(updatedAt);
  return !Number.isNaN(t) && now - t >= ARR_STALE_MS;
}

/** The clock time of an ISO stamp, "10:42 AM". */
export function clockTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "a while ago";
  return d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
}

function count(n: number): string {
  return n.toLocaleString("en-US");
}

/** Details-stage errors/refusals are separate from the folder scan's files. */
function arrCountsTail(entry: ArrAppStatusLike): string {
  const parts: string[] = [];
  if (entry.errors) parts.push(plural(entry.errors, "details error", "details errors"));
  if (entry.refused) parts.push(`${count(entry.refused)} refused`);
  return parts.length ? `, ${parts.join(", ")}` : "";
}


// ---------------------------------------------------------------------------
// Music videos
// ---------------------------------------------------------------------------
function musicVideosRow(inputs: ScanInputs): ScanRow {
  const { musicVideos: mv, folders } = inputs;
  const now = inputs.now ?? Date.now();
  const running = mv?.state === "running";

  let state: ScanRowState;
  if (running) state = "running";
  else if (mv && (mv.errors > 0 || !!mv.last_error)) state = "error";
  else if (mv && mv.finished_at) state = "idle";
  else state = "never";

  const progress =
    mv && running && mv.total > 0
      ? { done: mv.count, total: mv.total, percent: percentOf(mv.count, mv.total) }
      : null;

  let result: string;
  if (!mv) result = "";
  else if (running) result = mv.total > 0 ? `${mv.count} of ${mv.total} files` : `${plural(mv.count, "file", "files")} seen`;
  else if (state === "never") result = "Not scanned yet";
  else {
    const parts = [`${mv.added} added`];
    if (mv.missing) parts.push(`${mv.missing} missing`);
    if (mv.errors) parts.push(plural(mv.errors, "error", "errors"));
    result = parts.join(", ");
  }

  let disabledReason: string | null = null;
  if (!mv || !folders) disabledReason = CHECKING;
  else if (running) disabledReason = "Scanning now.";
  else if ((folders.music_videos ?? 0) === 0) disabledReason = "Add a Music videos folder under Library folders first.";

  return {
    id: "music_videos", label: "Music videos", source: "music videos scan", state, progress, result,
    when: !running && mv ? whenText(mv.finished_at, now) : "",
    canStart: disabledReason === null, disabledReason,
    action: { kind: "music_videos" },
    hint: null,
    otherWarnings: [],
    leftAlone: null,
    errorItems: [],
    errorsUnlisted: 0,
  };
}

// ---------------------------------------------------------------------------
// Podcast feeds (refresh the feeds of the shows people follow)
// ---------------------------------------------------------------------------
function podcastFeedsRow(inputs: ScanInputs): ScanRow {
  const pr = inputs.podcastRefresh ?? null;
  const now = inputs.now ?? Date.now();
  const running = pr?.state === "running";

  let state: ScanRowState;
  if (running) state = "running";
  else if (pr && (pr.errors > 0 || !!pr.last_error)) state = "error";
  else if (pr && pr.finished_at) state = "idle";
  else state = "never";

  const progress =
    pr && running && pr.total > 0
      ? { done: pr.count, total: pr.total, percent: percentOf(pr.count, pr.total) }
      : null;

  let result: string;
  if (!pr) result = "";
  else if (running) result = pr.total > 0 ? `${pr.count} of ${pr.total} shows` : "Starting";
  else if (state === "never") result = "Not refreshed yet";
  else {
    const parts = [`${pr.added} new ${pr.added === 1 ? "episode" : "episodes"}`];
    if (pr.errors) parts.push(plural(pr.errors, "error", "errors"));
    result = parts.join(", ");
  }

  let disabledReason: string | null = null;
  if (!pr) disabledReason = CHECKING;
  else if (running) disabledReason = "Refreshing now.";

  return {
    id: "podcast_feeds", label: "Podcast feeds", source: "feed refresh", state, progress, result,
    when: !running && pr ? whenText(pr.finished_at, now) : "",
    canStart: disabledReason === null, disabledReason,
    action: { kind: "podcast_refresh" },
    hint: null,
    otherWarnings: [],
    leftAlone: null,
    errorItems: [],
    errorsUnlisted: 0,
  };
}

/** The ordered rows of the Scans list. */
export function buildScanRows(inputs: ScanInputs): ScanRow[] {
  const rows: ScanRow[] = [];
  const libs: [FolderLibraryId, string, ArrApp][] = [
    ["movies", "Movies", "radarr"],
    ["tv", "TV", "sonarr"],
    ["music", "Music", "lidarr"],
  ];
  for (const [id, label, app] of libs) {
    rows.push(folderRow(id, label, inputs, inputs.apps?.[app] ? app : undefined));
  }
  rows.push(musicVideosRow(inputs));
  rows.push(folderRow("podcasts", "Podcasts", inputs));
  rows.push(podcastFeedsRow(inputs));
  return rows;
}

// ---------------------------------------------------------------------------
// Scan all
// ---------------------------------------------------------------------------
export type ScanAllPlan = {
  /** Every row the button will start. */
  rowIds: ScanRowId[];
  /** One folder-scan request for these libraries (empty: none). */
  libraries: FolderLibraryId[];
  musicVideos: boolean;
};

/** What Scan all starts: exactly the rows whose own button is on, so a row that
 *  is running (or has nothing to scan) is skipped. The folder libraries go in
 *  one request, which also queues their details on the server. */
export function scanAllPlan(rows: ScanRow[]): ScanAllPlan {
  // Refreshing podcast feeds is not a scan of anything on disk: it keeps its own button.
  const startable = rows.filter(
    (r) => r.canStart && r.state !== "running" && r.action.kind !== "podcast_refresh",
  );
  const libraries: FolderLibraryId[] = [];
  let musicVideos = false;
  for (const row of startable) {
    if (row.action.kind === "folder") libraries.push(row.action.library);
    else musicVideos = true;
  }
  return {
    rowIds: startable.map((r) => r.id),
    libraries,
    musicVideos,
  };
}

// ---------------------------------------------------------------------------
// Folded summary and errors
// ---------------------------------------------------------------------------
/** The card's folded line: what runs now, what failed, or that it is idle.
 *  A running or failed scan needs attention (the card opens itself). */
export function scansSummary(rows: ScanRow[]): { text: string; attention: boolean } {
  if (rows.length === 0) return { text: "", attention: false };
  const running = rows.filter((r) => r.state === "running");
  if (running.length > 0) {
    const names = running.map((r) => r.label).join(", ");
    const only = running.length === 1 ? running[0] : null;
    const pct = only?.progress ? ` ${only.progress.percent}%` : "";
    return { text: `Running: ${names}${pct}`, attention: true };
  }
  const failed = rows.filter((r) => r.state === "error");
  if (failed.length > 0) {
    return { text: `Needs attention: ${failed.map((r) => r.label).join(", ")}`, attention: true };
  }
  if (rows.every((r) => r.state === "never")) return { text: "Not scanned yet", attention: false };
  const warnings = rows.filter((r) => r.state === "warning").length;
  return { text: warnings ? `Up to date (${plural(warnings, "warning", "warnings")})` : "Up to date", attention: false };
}

/** The last error text of each status, once each, for the red lines under the list. */
export function scanErrors(inputs: ScanInputs): string[] {
  const texts = [
    inputs.folder?.last_error, inputs.musicVideos?.last_error, inputs.podcastRefresh?.last_error,
    inputs.arr?.last_error,
  ];
  const out: string[] = [];
  for (const t of texts) {
    const text = (t ?? "").trim();
    if (text && !out.includes(text)) out.push(text);
  }
  return out;
}
