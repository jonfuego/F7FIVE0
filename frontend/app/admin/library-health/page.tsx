// /admin/library-health
//
// Each count tile opens its own list below it, and the URL
// carries the open list as ?view= (lib/library-health-view.ts), so a Needs
// attention link or a Scans row lands on the list it talks about.

"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { AdminPageHeader } from "@/components/admin/AdminPageHeader";
import { apiGet, apiDelete, apiPost, ApiError } from "@/lib/client-api";
import {
  HEALTH_EMPTY_TEXT, HEALTH_PAGE_SIZE, HEALTH_VIEWS, HEALTH_VIEW_LABEL, healthTileCount,
  healthViewFromSearch, healthViewHref, type HealthView,
} from "@/lib/library-health-view";
import { smallButtonCls } from "../admin-ui";
import { emptyMissingListText, kindBreakdown, kindTotal } from "@/lib/library-health";

type HealthCounts = {
  missing_files_total: number;
  missing_files_eligible: number;
  probe_errors: number;
  unreachable_folders: number;
  possible_duplicates: number;
  unmatched: Record<string, number>;
  missing_art: Record<string, number>;
};

type MissingFileItem = {
  media_file_id: string;
  path: string;
  item_title: string | null;
  library_kind: string | null;
  days_missing: number;
};

type HealthFileItem = {
  media_file_id: string;
  path: string;
  item_title: string | null;
  library_kind: string | null;
  kind: string;
  state: string;
  days_missing: number | null;
  eligible: boolean;
};

type HealthFilesPage = { total: number; items: HealthFileItem[] };
type PossibleDuplicate = {
  id: string;
  kind: "movie" | "series" | "artist" | "album";
  title: string;
  reason: "title_only" | "active_undo";
  year: number | null;
  artist: string | null;
};
type PossibleDuplicatesPage = { total: number; items: PossibleDuplicate[] };

type UnreachableFolder = { path: string; library_kind: string };
type ProtectedRoot = { root_id: string; path: string; library_kind: string; known_ready: number };

const PROTECTED_ROOTS = "/api/admin/library/health/protected-roots";

const LIST_DESCRIPTION: Record<HealthView, string> = {
  missing: "Every file the last scan could not find on disk, longest missing first.",
  eligible:
    "Missing for 7 or more days while their library folder is reachable. Removing a file deletes the item when it was the last file for that item.",
  errors: "Files on disk that ffprobe could not read: damaged, incomplete, or not a media file. Fix or replace the file, then scan again.",
  unreachable: "Library folders the F7FIVE0 service cannot open right now. Their files keep their state until the folder is back.",
  "possible-duplicates": "Titles that match without enough evidence to merge, and albums kept separate so a manual artist merge can still be undone. Nothing is changed from this list.",
};

function errorText(err: unknown, fallback: string): string {
  return err instanceof Error ? err.message : fallback;
}

export default function LibraryHealthPage() {
  const [counts, setCounts] = useState<HealthCounts | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  // Read from the URL after mount, so the page needs no Suspense boundary.
  const [view, setView] = useState<HealthView | null>(null);

  const loadCounts = useCallback(async () => {
    try {
      setCounts(await apiGet<HealthCounts>("/api/admin/library/health"));
      setLoadError(null);
    } catch (err) {
      setLoadError(errorText(err, "Failed to load health data."));
    }
  }, []);

  useEffect(() => {
    setView(healthViewFromSearch(window.location.search));
    void loadCounts();
  }, [loadCounts]);

  function choose(next: HealthView) {
    setView(next);
    window.history.replaceState(null, "", healthViewHref(next));
  }

  return (
    <>
      <AdminPageHeader title="Library health">
        Missing files, probe errors, unreachable folders, and possible duplicates. Pick a count to see the list behind it.
      </AdminPageHeader>

      {loadError && <p className="body-2 mb-4 text-hive-text">{loadError}</p>}

      {counts && (
        <div role="tablist" aria-label="Library health lists" className="mb-6 grid grid-cols-2 gap-3 min-[600px]:grid-cols-3 min-[1000px]:grid-cols-5">
          {HEALTH_VIEWS.map((v) => (
            <CountTile
              key={v}
              label={HEALTH_VIEW_LABEL[v]}
              value={healthTileCount(v, counts)}
              selected={view === v}
              onSelect={() => choose(v)}
              controls={`health-list-${v}`}
            />
          ))}
        </div>
      )}

      {counts && (
        <div className="mb-6 grid grid-cols-2 gap-3 min-[600px]:grid-cols-4">
          <InfoTile label="Unmatched" value={kindTotal(counts.unmatched)} detail={kindBreakdown(counts.unmatched)} />
          <InfoTile label="Missing art" value={kindTotal(counts.missing_art)} detail={kindBreakdown(counts.missing_art)} />
        </div>
      )}

      <div id="protected-roots">
        <ProtectedRootList />
      </div>

      {view ? (
        <section
          id={`health-list-${view}`}
          role="tabpanel"
          aria-labelledby={`health-heading-${view}`}
          data-testid={`health-list-${view}`}
        >
          <h2 id={`health-heading-${view}`} className="title-3 mb-1 text-ink">
            {HEALTH_VIEW_LABEL[view]}
          </h2>
          <p className="body-2 mb-4 max-w-2xl text-ink-2">{LIST_DESCRIPTION[view]}</p>
          {view === "eligible" ? (
            <EligibleList onChanged={loadCounts} missingTotal={counts?.missing_files_total ?? 0} />
          ) : view === "unreachable" ? (
            <UnreachableList />
          ) : view === "possible-duplicates" ? (
            <PossibleDuplicatesList />
          ) : (
            <FileList key={view} state={view === "missing" ? "missing" : "error"} onChanged={loadCounts} />
          )}
        </section>
      ) : null}
    </>
  );
}

function ProtectedRootList() {
  const [roots, setRoots] = useState<ProtectedRoot[]>([]);
  const [accepting, setAccepting] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    apiGet<ProtectedRoot[]>(PROTECTED_ROOTS, { signal: controller.signal })
      .then(setRoots)
      .catch(() => {
        if (!controller.signal.aborted) setError("Could not load protected library folders. Reload to try again.");
      });
    return () => controller.abort();
  }, []);

  async function accept(root: ProtectedRoot) {
    if (accepting || !window.confirm(
      `Accept the current state for ${root.path}?\n\nOnly do this if the folder is mounted and the files were intentionally removed. Future scans can mark files missing in this folder.`,
    )) return;

    setAccepting(root.root_id);
    setNotice(null);
    setError(null);
    const removeRoot = () => setRoots((prev) => prev.filter((r) => r.root_id !== root.root_id));
    try {
      await apiPost<void>(`${PROTECTED_ROOTS}/${root.root_id}/accept`, undefined);
      removeRoot();
      setNotice(`Accepted the current state for ${root.path}. Future scans can mark files missing there.`);
    } catch (err) {
      if (err instanceof ApiError && ["root_not_found", "root_not_protected"].includes(err.detail ?? "")) {
        removeRoot();
        setError(`No action taken: ${root.path} is no longer listed as protected.`);
      } else {
        setError(`Could not accept the current state for ${root.path}: ${errorText(err, "Request failed.")}`);
      }
    } finally {
      setAccepting(null);
    }
  }

  if (roots.length === 0 && !notice && !error) return null;
  return (
    <section className="mb-6" aria-labelledby="protected-roots-heading">
      <h2 id="protected-roots-heading" className="title-3 mb-1 text-ink">Protected library folders</h2>
      {notice && <p role="status" className="body-2 mb-2 break-words text-ink">{notice}</p>}
      {error && <p role="alert" className="body-2 mb-2 break-words text-hive-text">{error}</p>}
      {roots.length > 0 && <>
        <p className="body-2 mb-4 max-w-2xl text-ink-2">
          When a scan finds too few known files in one folder, it leaves the rest in the library.
          Accept the current state only if the folder is mounted and the files were intentionally removed.
        </p>
        <ul className="space-y-2">
          {roots.map((root) => (
            <FileRow key={root.root_id} path={root.path} title={null}
              meta={`${root.library_kind} · ${root.known_ready.toLocaleString("en-US")} known files`}
              action={
                <button type="button" className={`${smallButtonCls} min-h-tap shrink-0`} disabled={accepting !== null}
                  aria-label={`Accept the current state for ${root.path}`} onClick={() => void accept(root)}>
                  {accepting === root.root_id ? "Accepting…" : "Accept the current state"}
                </button>
              }
            />
          ))}
        </ul>
      </>}
    </section>
  );
}

function CountTile({
  label, value, selected, onSelect, controls,
}: {
  label: string;
  value: number;
  selected: boolean;
  onSelect: () => void;
  controls: string;
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={selected}
      aria-controls={controls}
      onClick={onSelect}
      className={`min-h-tap border p-4 text-left transition hover:border-ink-3 ${
        selected ? "border-ink-2 bg-surface-3" : "border-transparent bg-surface-2"
      }`}
    >
      <span className="caption block text-ink-2">{label}</span>
      <span className="title-2 block tabular-nums text-ink">{value.toLocaleString("en-US")}</span>
    </button>
  );
}

/** A count with no list behind it (unmatched items and missing art are fixed
 *  from each item's page), so it is not a tab. */
function InfoTile({ label, value, detail }: { label: string; value: number; detail: string }) {
  return (
    <div className="border border-transparent bg-surface-2 p-4">
      <span className="caption block text-ink-2">{label}</span>
      <span className="title-2 block tabular-nums text-ink">{value.toLocaleString("en-US")}</span>
      {detail ? <span className="caption block tabular-nums text-ink-3">{detail}</span> : null}
    </div>
  );
}

function useRemove(onRemoved: (id: string) => void) {
  const [removing, setRemoving] = useState<Set<string>>(new Set());
  const [removeErrors, setRemoveErrors] = useState<Record<string, string>>({});

  async function removeFile(id: string) {
    setRemoving((prev) => new Set(prev).add(id));
    setRemoveErrors((prev) => { const n = { ...prev }; delete n[id]; return n; });
    try {
      await apiDelete(`/api/admin/library/health/missing-files/${id}`);
      onRemoved(id);
    } catch (err) {
      const msg =
        err instanceof ApiError && err.detail === "file_present"
          ? "File is back on disk."
          : errorText(err, "Remove failed.");
      setRemoveErrors((prev) => ({ ...prev, [id]: msg }));
    } finally {
      setRemoving((prev) => { const n = new Set(prev); n.delete(id); return n; });
    }
  }

  return { removing, removeErrors, removeFile };
}

function FileRow({
  path, title, meta, error, action,
}: {
  path: string;
  title: string | null;
  meta: string;
  error?: string;
  action?: ReactNode;
}) {
  return (
    <li className="flex flex-col gap-1 border border-line bg-surface-1 p-3 min-[600px]:flex-row min-[600px]:items-center min-[600px]:justify-between">
      <div className="min-w-0">
        {title && <p className="body-1 truncate font-medium text-ink">{title}</p>}
        <p className="caption break-all text-ink-2">{path}</p>
        {meta ? <p className="caption tabular-nums text-ink-3">{meta}</p> : null}
        {error ? <p className="caption text-hive-text">{error}</p> : null}
      </div>
      {action}
    </li>
  );
}

function daysText(days: number | null): string {
  if (days === null) return "";
  return `Missing ${days} ${days === 1 ? "day" : "days"}`;
}

function EligibleList({ onChanged, missingTotal }: { onChanged: () => void; missingTotal: number }) {
  const [items, setItems] = useState<MissingFileItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { removing, removeErrors, removeFile } = useRemove((id) => {
    setItems((prev) => (prev ?? []).filter((f) => f.media_file_id !== id));
    onChanged();
  });

  useEffect(() => {
    apiGet<MissingFileItem[]>("/api/admin/library/health/missing-files")
      .then(setItems)
      .catch((err) => setError(errorText(err, "Failed to load the list.")));
  }, []);

  if (error) return <p className="body-2 text-hive-text">{error}</p>;
  if (items === null) return <div className="h-16 animate-pulse bg-surface-2" />;
  // The list only holds files missing 7+ days in a reachable folder, so say how
  // many are missing in all (lib/library-health.ts), not just "none eligible".
  if (items.length === 0) return <p className="body-2 text-ink-2">{emptyMissingListText(missingTotal)}</p>;
  return (
    <ul className="space-y-2">
      {items.map((f) => (
        <FileRow
          key={f.media_file_id}
          path={f.path}
          title={f.item_title}
          meta={`${daysText(f.days_missing)}${f.library_kind ? ` · ${f.library_kind}` : ""}`}
          error={removeErrors[f.media_file_id]}
          action={
            <button
              type="button"
              className={smallButtonCls}
              disabled={removing.has(f.media_file_id)}
              onClick={() => void removeFile(f.media_file_id)}
            >
              {removing.has(f.media_file_id) ? "Removing..." : "Remove"}
            </button>
          }
        />
      ))}
    </ul>
  );
}

function FileList({ state, onChanged }: { state: "missing" | "error"; onChanged: () => void }) {
  const [items, setItems] = useState<HealthFileItem[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { removing, removeErrors, removeFile } = useRemove((id) => {
    setItems((prev) => prev.filter((f) => f.media_file_id !== id));
    setTotal((t) => (t === null ? t : Math.max(0, t - 1)));
    onChanged();
  });

  const loadPage = useCallback(async (offset: number) => {
    setLoading(true);
    try {
      const page = await apiGet<HealthFilesPage>(
        `/api/admin/library/health/files?state=${state}&limit=${HEALTH_PAGE_SIZE}&offset=${offset}`,
      );
      setItems((prev) => (offset === 0 ? page.items : [...prev, ...page.items]));
      setTotal(page.total);
      setError(null);
    } catch (err) {
      setError(errorText(err, "Failed to load the list."));
    } finally {
      setLoading(false);
    }
  }, [state]);

  useEffect(() => {
    void loadPage(0);
  }, [loadPage]);

  const view: HealthView = state === "missing" ? "missing" : "errors";
  if (error) return <p className="body-2 text-hive-text">{error}</p>;
  if (total === null) return <div className="h-16 animate-pulse bg-surface-2" />;
  if (total === 0) return <p className="body-2 text-ink-2">{HEALTH_EMPTY_TEXT[view]}</p>;
  return (
    <>
      <p className="caption mb-2 tabular-nums text-ink-3">
        Showing {items.length.toLocaleString("en-US")} of {total.toLocaleString("en-US")}
      </p>
      <ul className="space-y-2">
        {items.map((f) => {
          const kind = f.library_kind ?? f.kind;
          const meta = state === "missing"
            ? `${daysText(f.days_missing)} · ${kind}${f.eligible ? " · eligible for cleanup" : ""}`
            : kind;
          return (
            <FileRow
              key={f.media_file_id}
              path={f.path}
              title={f.item_title}
              meta={meta}
              error={removeErrors[f.media_file_id]}
              action={
                f.eligible ? (
                  <button
                    type="button"
                    className={smallButtonCls}
                    disabled={removing.has(f.media_file_id)}
                    onClick={() => void removeFile(f.media_file_id)}
                  >
                    {removing.has(f.media_file_id) ? "Removing..." : "Remove"}
                  </button>
                ) : undefined
              }
            />
          );
        })}
      </ul>
      {items.length < total ? (
        <button
          type="button"
          className={`${smallButtonCls} mt-3 min-h-tap`}
          disabled={loading}
          onClick={() => void loadPage(items.length)}
        >
          {loading ? "Loading..." : `Show ${Math.min(HEALTH_PAGE_SIZE, total - items.length)} more`}
        </button>
      ) : null}
    </>
  );
}

const DUPLICATE_KIND_LABEL: Record<PossibleDuplicate["kind"], string> = {
  movie: "Movie", series: "Series", artist: "Artist", album: "Album",
};

function PossibleDuplicatesList() {
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<PossibleDuplicatesPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    apiGet<PossibleDuplicatesPage>(
      `/api/admin/library/health/possible-duplicates?limit=${HEALTH_PAGE_SIZE}&offset=${offset}`,
      { signal: controller.signal },
    ).then((result) => {
      if (!controller.signal.aborted) setPage(result);
    }).catch((err) => {
      if (!controller.signal.aborted) setError(errorText(err, "Failed to load possible duplicates."));
    });
    return () => controller.abort();
  }, [attempt, offset]);

  function load(next: number) {
    setPage(null);
    setError(null);
    setOffset(next);
    setAttempt((current) => current + 1);
  }

  if (error) return (
    <>
      <p role="alert" className="body-2 text-hive-text">{error}</p>
      <button type="button" className={smallButtonCls} onClick={() => load(offset)}>Try again</button>
    </>
  );
  if (!page) return <p role="status" className="body-2 text-ink-2">Loading possible duplicates…</p>;

  const { items, total } = page;
  return (
    <>
      <p role="status" className="caption mb-2 tabular-nums text-ink-3">
        {items.length > 0
          ? `Showing ${(offset + 1).toLocaleString("en-US")}–${(offset + items.length).toLocaleString("en-US")} of ${total.toLocaleString("en-US")}`
          : total === 0 ? HEALTH_EMPTY_TEXT["possible-duplicates"] : "No candidates on this page."}
      </p>
      {items.length > 0 && <ul aria-label="Possible duplicate candidates" className="space-y-2">
        {items.map((item) => (
          <li key={`${item.kind}:${item.id}`} className="border border-line bg-surface-1 p-3">
            <p className="body-1 break-words font-medium text-ink">{item.title}{item.year !== null ? ` (${item.year})` : ""}</p>
            <p className="caption text-ink-2">
              {DUPLICATE_KIND_LABEL[item.kind]}{item.artist ? ` · ${item.artist}` : ""} · {item.reason === "active_undo" ? "A manual merge can still be undone" : "Title-only match"}
            </p>
          </li>
        ))}
      </ul>}
      {(offset > 0 || offset + items.length < total) && <div className="mt-3 flex gap-2">
        <button type="button" className={smallButtonCls} disabled={offset === 0}
          onClick={() => load(Math.max(0, offset - HEALTH_PAGE_SIZE))}>Previous page</button>
        <button type="button" className={smallButtonCls} disabled={offset + items.length >= total}
          onClick={() => load(offset + HEALTH_PAGE_SIZE)}>Next page</button>
      </div>}
    </>
  );
}

function UnreachableList() {
  const [items, setItems] = useState<UnreachableFolder[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiGet<UnreachableFolder[]>("/api/admin/library/health/unreachable-folders")
      .then(setItems)
      .catch((err) => setError(errorText(err, "Failed to load the list.")));
  }, []);

  if (error) return <p className="body-2 text-hive-text">{error}</p>;
  if (items === null) return <div className="h-16 animate-pulse bg-surface-2" />;
  if (items.length === 0) return <p className="body-2 text-ink-2">{HEALTH_EMPTY_TEXT.unreachable}</p>;
  return (
    <>
      <ul className="space-y-2">
        {items.map((f) => (
          <FileRow key={f.path} path={f.path} title={null} meta={f.library_kind} />
        ))}
      </ul>
      <p className="body-2 mt-3 text-ink-2">
        A network share needs a Windows sign-in for its server, and a drive letter needs a path mapping.{" "}
        <Link href="/admin/library-folders" className="font-semibold text-hive-text hover:underline">
          Open Library folders
        </Link>
      </p>
    </>
  );
}
