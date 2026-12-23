// /mixes — record-store wall. 11 distinct playbills, one per existing
// auto-playlist kind. Non-parameterized kinds play on click;
// parameterized kinds open an inline picker. Existing playAlbum /
// addToQueue wiring preserved verbatim through MixCard.

"use client";

import { AuthShell } from "@/components/AuthShell";
import { MixCard } from "@/components/mixes/MixCard";
import { useViewPref } from "@/lib/use-view-pref";
import { useMixArt } from "@/lib/use-mix-art";

const MIXES = [
  {
    kind: "random",
    tag: "Wildcard",
    title: "Random",
    buildUrl: () => "/api/library/auto-playlist/random?limit=100",
  },
  {
    kind: "recently-added",
    tag: "Fresh",
    title: "Recently Added",
    buildUrl: () => "/api/library/auto-playlist/recently-added?limit=100",
  },
  {
    kind: "continue-listening",
    tag: "Pick Up",
    title: "Continue Listening",
    buildUrl: () => "/api/library/auto-playlist/continue-listening?limit=50",
  },
  {
    kind: "most-played",
    tag: "Top Spins",
    title: "Most Played",
    buildUrl: () => "/api/library/auto-playlist/most-played?limit=100&window=all",
  },
  {
    kind: "never-played",
    tag: "Untouched",
    title: "Never Played",
    buildUrl: () => "/api/library/auto-playlist/never-played?limit=100",
  },
  {
    kind: "recently-played",
    tag: "Last Spun",
    title: "Recently Played",
    buildUrl: () => "/api/library/auto-playlist/recently-played?limit=100",
  },
  {
    kind: "artist-random",
    tag: "Catalog",
    title: "Artist Random",
    buildUrl: (input?: Record<string, string>) => {
      const id = (input?.artist_id ?? "").trim();
      if (!id) return null;
      return `/api/library/auto-playlist/by-artist/${encodeURIComponent(id)}?limit=100`;
    },
    picker: {
      fields: [
        { kind: "text" as const, name: "artist_id", label: "Artist id", placeholder: "paste artist UUID" },
      ],
    },
  },
  {
    kind: "by-year",
    tag: "Annual",
    title: "By Year",
    buildUrl: (input?: Record<string, string>) => {
      const year = (input?.year ?? "").trim();
      if (!/^\d{4}$/.test(year)) return null;
      return `/api/library/auto-playlist/by-year/${year}?limit=100`;
    },
    picker: {
      fields: [
        { kind: "number" as const, name: "year", label: "Year", placeholder: "1985", min: 1900, max: 2100 },
      ],
    },
  },
  {
    kind: "by-decade",
    tag: "Decade",
    title: "By Decade",
    buildUrl: (input?: Record<string, string>) => {
      const decade = (input?.decade ?? "").trim();
      if (!/^\d{4}$/.test(decade)) return null;
      return `/api/library/auto-playlist/by-decade/${decade}?limit=100`;
    },
    picker: {
      fields: [
        { kind: "number" as const, name: "decade", label: "Decade (start year)", placeholder: "1990", min: 1900, max: 2100 },
      ],
    },
  },
  {
    kind: "by-genre",
    tag: "Genre",
    title: "By Genre",
    buildUrl: (input?: Record<string, string>) => {
      const slug = (input?.genre_slug ?? "").trim();
      if (!slug) return null;
      return `/api/library/auto-playlist/by-genre/${encodeURIComponent(slug)}?limit=100`;
    },
    picker: {
      fields: [
        { kind: "text" as const, name: "genre_slug", label: "Genre", placeholder: "rock" },
      ],
    },
  },
  {
    kind: "artist-radio",
    tag: "Radio",
    title: "Artist Radio",
    buildUrl: (input?: Record<string, string>) => {
      const id = (input?.artist_id ?? "").trim();
      if (!id) return null;
      return `/api/library/auto-playlist/artist-radio/${encodeURIComponent(id)}?limit=100`;
    },
    picker: {
      fields: [
        { kind: "text" as const, name: "artist_id", label: "Artist id", placeholder: "paste artist UUID" },
      ],
    },
  },
];

export default function MixesPage() {
  // Saved view: the last values typed into each mix's picker (year, decade,
  // genre, artist), stored on the server per user.
  const [inputs, setInputs] = useViewPref("mixes.inputs");
  const { overrides, isAdmin, reload } = useMixArt();
  return (
    <AuthShell>
      <h1 className="page-title">Mixes</h1>

      <div className="playbills">
        {MIXES.map((m, i) => (
          <MixCard
            key={m.kind}
            kind={m.kind}
            tag={m.tag}
            title={m.title}
            buildUrl={m.buildUrl}
            picker={m.picker}
            index={i + 1}
            mixArt={overrides}
            isAdmin={isAdmin}
            onArtChanged={reload}
            savedValues={inputs[m.kind]}
            onSaveValues={(v) => setInputs({ ...inputs, [m.kind]: v })}
          />
        ))}
      </div>
    </AuthShell>
  );
}
