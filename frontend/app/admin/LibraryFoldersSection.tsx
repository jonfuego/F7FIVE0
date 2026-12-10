// Admin > Library folders. Each library (Movies, TV shows, Music, Music
// videos, Podcasts) can use several source folders. Paths are typed (the browser
// can't browse the server's drives); after saving, the server reports which
// folders it can open, as the account its services run under, and starts a
// folder scan. Watching and starting scans lives in Admin > Scans.
//
// TV and music merge across folders, and so do movies: the same movie in two
// folders is one movie with a Version picker. Removing a folder takes its items out of the library without
// deleting anything. See app/services/library_folders.py.
//
// NAS sign-in: the services run as LocalSystem, which has no account on a NAS,
// so a UNC share (\\server\share) shows "can't open" until an admin enters a
// Windows sign-in for that server here. The password is sent once, encrypted
// on the server with DPAPI, and never comes back to the browser. One sign-in
// covers every share on that server. See app/services/nas_auth.py.

"use client";

import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPut, apiDelete, ApiError } from "@/lib/client-api";
import { storageSummary, storageWarning, type PodcastStorage } from "@/lib/podcast-storage";
import type {
  LibraryFolder,
  LibraryFolderKind,
  LibraryFolderReason,
  LibraryFolders,
  NasSaveResult,
} from "@/lib/types";

type Draft = Record<LibraryFolderKind, string[]>;

const DETAILS_APP: Partial<Record<LibraryFolderKind, string>> = {
  movies: "Radarr", tv: "Sonarr", music: "Lidarr",
};

const HINT: Record<LibraryFolderKind, string> = {
  movies: "The same movie in two folders shows up once, with a Version picker.",
  tv: "Shows merge across folders: seasons on two drives make one show.",
  music: "Artists and albums merge across folders.",
  music_videos: "Artists merge across folders.",
  podcasts: "One folder per show, one audio file per episode. Downloads go to the first folder that opens.",
};

// Plain text for each reason the server reports when it can't open a folder.
const REASON_TEXT: Partial<Record<LibraryFolderReason, string>> = {
  not_found: "folder not found",
  bad_credentials: "wrong username or password",
  unreachable: "can't reach the NAS",
  share_not_found: "share not found",
  access_denied: "this account can't open the folder",
  credential_conflict: "Windows already has a different sign-in for this NAS",
  account_blocked: "account locked or disabled",
};

function isUnc(path: string): boolean {
  return path.startsWith("\\\\");
}

// \\fuegonas\The Hive\Movies -> "fuegonas" (lowercased, the per-server key).
function serverOf(path: string): string {
  const parts = path
    .replace(/\//g, "\\")
    .replace(/^\\+/, "")
    .split("\\")
    .filter(Boolean);
  return (parts[0] ?? "").toLowerCase();
}

function toDraft(data: LibraryFolders): Draft {
  const d = { movies: [], tv: [], music: [], music_videos: [], podcasts: [] } as Draft;
  for (const lib of data.libraries) d[lib.kind] = lib.folders.map((f) => f.path);
  return d;
}

function same(a: Draft, b: Draft): boolean {
  return (Object.keys(a) as LibraryFolderKind[]).every(
    (k) => a[k].length === b[k].length && a[k].every((p, i) => p === b[k][i]),
  );
}

export function LibraryFoldersSection({ onSaved }: { onSaved?: () => void }) {
  const [data, setData] = useState<LibraryFolders | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [adding, setAdding] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);

  // NAS sign-in inline form. Keyed by the row it hangs under; the credential
  // itself applies to the whole server.
  const [nasForm, setNasForm] = useState<{ key: string; server: string } | null>(null);
  const [nasUser, setNasUser] = useState("");
  const [nasPass, setNasPass] = useState("");
  const [nasBusy, setNasBusy] = useState(false);
  const [nasError, setNasError] = useState<string | null>(null);
  const [nasNotice, setNasNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await apiGet<LibraryFolders>("/api/admin/library-folders");
      setData(res);
      setDraft(toDraft(res));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load library folders.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  if (!data || !draft) {
    return error ? (
      <p className="text-xs text-hive-text">{error}</p>
    ) : (
      <div className="h-24 animate-pulse rounded-lg bg-surface-2" />
    );
  }

  const saved = toDraft(data);
  const dirty = !same(draft, saved);
  // Per saved folder: its reachability, reason, and NAS username (UNC only).
  const meta = new Map<string, LibraryFolder>();
  for (const lib of data.libraries)
    for (const f of lib.folders) meta.set(`${lib.kind}|${f.path}`, f);

  function addFolder(kind: LibraryFolderKind) {
    const value = (adding[kind] ?? "").trim().replace(/^"|"$/g, "");
    if (!value || !draft) return;
    if (draft[kind].some((p) => p.toLowerCase() === value.toLowerCase())) {
      setAdding({ ...adding, [kind]: "" });
      return;
    }
    setDraft({ ...draft, [kind]: [...draft[kind], value] });
    setAdding({ ...adding, [kind]: "" });
    setStatus(null);
  }

  function removeFolder(kind: LibraryFolderKind, path: string) {
    if (!draft) return;
    setDraft({ ...draft, [kind]: draft[kind].filter((p) => p !== path) });
    setStatus(null);
  }

  async function save() {
    if (!draft || busy) return;
    setBusy(true);
    setError(null);
    setStatus(null);
    try {
      const res = await apiPut<LibraryFolders>("/api/admin/library-folders", { folders: draft });
      setData(res);
      setDraft(toDraft(res));
      // Saving starts a scan on the server; the Scans card looks for it now and
      // again once the job has had time to mark itself running.
      onSaved?.();
      window.setTimeout(() => onSaved?.(), 2000);
      const offline = res.libraries.flatMap((l) => l.folders).filter((f) => !f.reachable).length;
      setStatus(
        offline
          ? `Saved. Scanning now (see Scans). ${offline} folder${offline === 1 ? "" : "s"} can't be opened by the server yet.`
          : "Saved. Scanning now (see Scans); new items show up as they're found.",
      );
    } catch (err) {
      if (err instanceof ApiError && err.detail) setError(err.detail);
      else setError(err instanceof Error ? err.message : "Could not save.");
    } finally {
      setBusy(false);
    }
  }

  function openNasForm(key: string, server: string, currentUser: string | null) {
    setNasForm({ key, server });
    setNasUser(currentUser ?? "");
    setNasPass("");
    setNasError(null);
    setNasNotice(null);
  }

  function closeNasForm() {
    setNasForm(null);
    setNasUser("");
    setNasPass("");
    setNasError(null);
  }

  async function saveNas(server: string) {
    if (nasBusy) return;
    if (!nasUser.trim() || !nasPass) {
      setNasError("Enter the NAS username and password.");
      return;
    }
    setNasBusy(true);
    setNasError(null);
    setNasNotice(null);
    try {
      const res = await apiPut<NasSaveResult>(
        `/api/admin/nas-credentials/${encodeURIComponent(server)}`,
        { username: nasUser.trim(), password: nasPass },
      );
      const bad = res.shares.find((s) => s.reason !== "ok");
      closeNasForm();
      await load();
      setNasNotice(
        bad
          ? `Saved for \\\\${server}, but a share didn't connect: ${REASON_TEXT[bad.reason] ?? bad.reason}.`
          : `Signed in to \\\\${server}. Rechecked every folder on it.`,
      );
    } catch (err) {
      if (err instanceof ApiError && err.detail) setNasError(String(err.detail));
      else setNasError(err instanceof Error ? err.message : "Could not sign in.");
    } finally {
      setNasBusy(false);
    }
  }

  async function removeNas(server: string) {
    if (nasBusy) return;
    setNasBusy(true);
    setNasError(null);
    setNasNotice(null);
    try {
      await apiDelete(`/api/admin/nas-credentials/${encodeURIComponent(server)}`);
      closeNasForm();
      await load();
      setNasNotice(`Removed the sign-in for \\\\${server}.`);
    } catch (err) {
      if (err instanceof ApiError && err.detail) setNasError(String(err.detail));
      else setNasError(err instanceof Error ? err.message : "Could not remove the sign-in.");
    } finally {
      setNasBusy(false);
    }
  }

  return (
    <div>
      <p className="text-xs text-ink-3">
        Each library can use more than one folder, on this PC or a network share
        (like <code>\\nas\media\Movies</code>). Type the path as the server sees it.
        Removing a folder takes its items out of the library; nothing is deleted.
        {data.source === "env" ? " These came from Setup; saving here replaces them." : ""}
      </p>

      <div className="mt-5 space-y-6">
        {data.libraries.map((lib) => {
          const kind = lib.kind;
          return (
            <div key={kind}>
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h3 className="text-sm font-medium text-ink">{lib.label}</h3>
                <span className="text-xs text-ink-3">
                  {lib.arr_managed && DETAILS_APP[kind]
                    ? `Scanned by F7FIVE0. ${DETAILS_APP[kind]} adds details when it is reachable.`
                    : HINT[kind]}
                </span>
              </div>
              <ul className="mt-2 space-y-1.5">
                {draft[kind].length === 0 ? (
                  <li className="text-xs text-ink-3">No folders. This library is off.</li>
                ) : (
                  draft[kind].map((path) => {
                    const key = `${kind}|${path}`;
                    const info = meta.get(key);
                    const known = info?.reachable;
                    const unc = isUnc(path);
                    const server = unc ? serverOf(path) : "";
                    const signedInAs = info?.signed_in_as ?? null;
                    const reasonText =
                      info && !info.reachable ? REASON_TEXT[info.reason] : undefined;
                    const formOpen = nasForm?.key === key;
                    return (
                      <li key={path} className="rounded-lg border border-line bg-surface-1">
                        <div className="flex items-center gap-3 px-3 py-2">
                          <span
                            className="min-w-0 flex-1 truncate font-mono text-xs text-ink"
                            title={path}
                          >
                            {path}
                          </span>
                          {known === undefined ? (
                            <span className="text-xs text-ink-3">not saved yet</span>
                          ) : known ? (
                            <span className="text-xs text-positive">found</span>
                          ) : (
                            <span
                              className="text-xs text-warning"
                              title="The server can't open this folder. Check the path, that the drive or NAS is on, and that the account the F7FIVE0 services run under can read it."
                            >
                              can&apos;t open
                            </span>
                          )}
                          <button
                            type="button"
                            onClick={() => removeFolder(kind, path)}
                            className={smallButtonCls}
                            aria-label={`Remove ${path}`}
                          >
                            Remove
                          </button>
                        </div>
                        {info && unc ? (
                          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-line px-3 py-1.5">
                            {reasonText ? (
                              <span className="text-xs text-warning">{reasonText}</span>
                            ) : null}
                            {signedInAs ? (
                              <span className="text-xs text-ink-2">
                                signed in as <span className="text-ink">{signedInAs}</span>
                              </span>
                            ) : (
                              <span className="text-xs text-ink-3">no NAS sign-in</span>
                            )}
                            <button
                              type="button"
                              onClick={() => openNasForm(key, server, signedInAs)}
                              className={smallButtonCls}
                            >
                              {signedInAs ? "Change sign-in" : "Sign in"}
                            </button>
                          </div>
                        ) : null}
                        {formOpen ? (
                          <form
                            className="space-y-2 border-t border-line px-3 py-3"
                            onSubmit={(e) => {
                              e.preventDefault();
                              void saveNas(server);
                            }}
                          >
                            <p className="text-xs text-ink-3">
                              One sign-in covers every share on <code>\\{server}</code>. The
                              password is stored encrypted on the server and never shown again.
                            </p>
                            <input
                              value={nasUser}
                              onChange={(e) => setNasUser(e.target.value)}
                              placeholder="Username (user, DOMAIN\user, or user@domain)"
                              autoComplete="off"
                              className={inputCls}
                              aria-label={`NAS username for \\\\${server}`}
                            />
                            <input
                              value={nasPass}
                              onChange={(e) => setNasPass(e.target.value)}
                              type="password"
                              autoComplete="off"
                              placeholder="Password"
                              className={inputCls}
                              aria-label={`NAS password for \\\\${server}`}
                            />
                            <div className="flex flex-wrap items-center gap-2">
                              <button type="submit" disabled={nasBusy} className={primaryButtonCls}>
                                {nasBusy ? "Saving..." : "Save"}
                              </button>
                              <button type="button" onClick={closeNasForm} className={smallButtonCls}>
                                Cancel
                              </button>
                              {signedInAs ? (
                                <button
                                  type="button"
                                  onClick={() => void removeNas(server)}
                                  disabled={nasBusy}
                                  className={smallButtonCls}
                                >
                                  Remove sign-in
                                </button>
                              ) : null}
                              {nasError ? <span className="text-xs text-hive-text">{nasError}</span> : null}
                            </div>
                          </form>
                        ) : null}
                      </li>
                    );
                  })
                )}
              </ul>
              <form
                className="mt-2 flex gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  addFolder(kind);
                }}
              >
                <input
                  value={adding[kind] ?? ""}
                  onChange={(e) => setAdding({ ...adding, [kind]: e.target.value })}
                  placeholder={
                    kind === "movies"
                      ? "D:\\Movies or \\\\nas\\media\\Movies"
                      : kind === "podcasts"
                        ? "D:\\Podcasts or \\\\nas\\media\\Podcasts"
                        : "Add a folder"
                  }
                  className={inputCls}
                  aria-label={`Add a ${lib.label} folder`}
                />
                <button type="submit" className={smallButtonCls} disabled={!(adding[kind] ?? "").trim()}>
                  Add
                </button>
              </form>
              {kind === "podcasts" && saved.podcasts.length > 0 ? <PodcastStorageNote /> : null}
            </div>
          );
        })}
      </div>

      <div className="mt-6 flex flex-wrap items-center gap-3">
        <button type="button" onClick={save} disabled={busy || !dirty} className={primaryButtonCls}>
          {busy ? "Saving..." : "Save folders"}
        </button>
        {dirty && !busy ? (
          <button type="button" onClick={() => setDraft(saved)} className={smallButtonCls}>
            Undo changes
          </button>
        ) : null}
        {error ? <span className="text-xs text-hive-text">{error}</span> : null}
        {status ? <span className="text-xs text-ink-2">{status}</span> : null}
        {nasNotice ? <span className="text-xs text-ink-2">{nasNotice}</span> : null}
      </div>
    </div>
  );
}

// What podcast downloads use and the room left on each podcasts folder's drive.
// There is no cap: a warning shows when free space drops below the server's
// PODCAST_FREE_SPACE_WARN_GB.
function PodcastStorageNote() {
  const [storage, setStorage] = useState<PodcastStorage | null>(null);
  useEffect(() => {
    let cancelled = false;
    apiGet<PodcastStorage>("/api/admin/podcasts/storage")
      .then((s) => {
        if (!cancelled) setStorage(s);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);
  if (!storage) return null;
  const warning = storageWarning(storage);
  return (
    <div className="mt-2 space-y-1" data-testid="podcast-storage">
      <p className="text-xs text-ink-2">{storageSummary(storage)}</p>
      {warning ? (
        <p className="text-xs text-warning" role="alert">
          {warning}
        </p>
      ) : null}
    </div>
  );
}

const inputCls =
  "w-full rounded-lg border border-line-strong bg-surface-1 px-3 py-2 text-sm text-ink outline-none focus:border-ink-2";

const primaryButtonCls =
  "rounded-lg bg-ink px-4 py-2 text-sm font-medium text-bg transition hover:bg-ink-2 disabled:cursor-not-allowed disabled:opacity-60";

const smallButtonCls =
  "rounded-md border border-line px-2.5 py-1 text-xs text-ink transition hover:border-ink-3 hover:text-ink disabled:cursor-not-allowed disabled:opacity-50";
