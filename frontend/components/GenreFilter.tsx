// One "Genre" button that opens a panel of genre chips (the library can have two dozen). Picking one
// closes the panel; click outside or Esc closes it too. The button shows the pick: "Genre: Action".

"use client";

import { useEffect, useRef, useState } from "react";
import { ALL_GENRES, genreButtonLabel } from "@/lib/genre-filter";

export function GenreFilter({
  genres,
  active,
  onChange,
}: {
  genres: string[];
  active: string;
  onChange: (genre: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    function onDown(e: MouseEvent) {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div className="genre-filter" ref={wrapRef}>
      <button
        type="button"
        className={`chip ${active !== ALL_GENRES ? "on" : ""}`}
        aria-haspopup="true"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {genreButtonLabel(active)}
      </button>
      {open ? (
        <div className="genre-panel" role="group" aria-label="Genre">
          {genres.map((g) => (
            <button
              key={g}
              type="button"
              className={`chip ${active === g ? "on" : ""}`}
              onClick={() => {
                onChange(g);
                setOpen(false);
              }}
            >
              {g}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
