// The library each *arr root folder belongs to, as a select per root. Shown inside an
// app's card only when the app's kind has two or more libraries. Saving a choice asks
// the server for a details pass, so records the scan deferred get matched.

"use client";

import { useEffect, useState } from "react";
import { apiGet, apiPut, ApiError } from "@/lib/client-api";
import { unchosenCount, wantsChoice, withChoice, type ArrLibraryMap } from "@/lib/arr-library-map";
import { Tip } from "@/components/Tip";

const inputCls =
  "w-full rounded-lg border border-line-strong bg-surface-1 px-3 py-2 text-sm text-ink outline-none focus:border-ink-2";

export function ArrRootLibraries({ app, reloadKey }: { app: string; reloadKey: string }) {
  const [map, setMap] = useState<ArrLibraryMap | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    let alive = true;
    apiGet<ArrLibraryMap>(`/api/admin/arr/${app}/library-map`)
      .then((m) => {
        if (alive) setMap(m);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [app, reloadKey]);

  async function choose(path: string, libraryId: string) {
    if (busy || !map) return;
    setBusy(path);
    setMessage(null);
    try {
      await apiPut(`/api/admin/arr/${app}/library-map`, { root: path, library_id: libraryId || null });
      setMap((m) => (m ? withChoice(m, path, libraryId || null) : m));
      setMessage({ ok: true, text: "Saved." });
    } catch (err) {
      const text = err instanceof ApiError && err.detail ? err.detail : "Could not save.";
      setMessage({ ok: false, text });
    } finally {
      setBusy(null);
    }
  }

  if (!map || !wantsChoice(map)) return null;
  const waiting = unchosenCount(map);

  return (
    <div className="mt-4 border-t border-line pt-3">
      <Tip text="Records in a root folder that no library folder holds wait until you pick its library." focusable>
        <h4 className="text-xs font-semibold text-ink">Library for each root folder</h4>
      </Tip>
      <div className="mt-2 space-y-2">
        {map.roots.map((r) => (
          <label key={r.path} className="grid items-center gap-2 text-xs text-ink-2 sm:grid-cols-2">
            <span className="break-all font-mono">{r.path}</span>
            <select
              value={r.library_id ?? ""}
              onChange={(e) => void choose(r.path, e.target.value)}
              disabled={busy !== null}
              className={inputCls}
              aria-label={`${map.label} library for ${r.path}`}
            >
              <option value="">No library chosen</option>
              {map.libraries.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.name}
                </option>
              ))}
            </select>
          </label>
        ))}
      </div>
      {message ? (
        <p role="status" className={`mt-2 text-xs ${message.ok ? "text-positive" : "text-hive-text"}`}>
          {message.text}
        </p>
      ) : waiting > 0 ? (
        <p className="mt-2 text-xs text-warning">
          {waiting === 1 ? "1 root folder has no library chosen." : `${waiting} root folders have no library chosen.`}
        </p>
      ) : null}
      {map.error ? <p className="mt-2 text-xs text-hive-text">{map.error}</p> : null}
    </div>
  );
}
