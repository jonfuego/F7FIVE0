# F7FIVE0: notes for AI coding sessions

Self-hosted media server (movies, TV, music, music videos, podcasts) for Windows.
Public domain (Unlicense). Read README.md for the product view and
INSTALL.md for the operator view.

## Layout

- `backend/`: FastAPI. Two apps, one codebase: `app.main:app` (API, :8001)
  and `app.stream:app` (stream gateway, :8002). Do not merge them. Podcasts
  (feeds, search, downloads, relay, local scan) are `services/podcasts/` and
  `api/podcasts.py`; the web and phone apps both have a Podcasts section.
- `frontend/`: Next.js 16 App Router, strict TypeScript, Tailwind. Built as
  a standalone bundle; runs as `node server.js` on :3001.
- `mobile/`: Expo SDK 54 + react-native-tvos 0.81, old architecture
  (phone, Android TV, Android Auto). `npm ci` relies on `.npmrc` legacy-peer-deps.
- `installer/`: `install.ps1` (does all the work, idempotent),
  `remote-access.ps1` (Tailscale / Cloudflare / port forwarding / token /
  off), `update.ps1` (the Admin > Updates updater, a SYSTEM task),
  `common.ps1` (helpers all of them dot-source), `uninstall.ps1`,
  `build-dist.ps1` (assembles the release payload; list new installer files
  there), `F7FIVE0.iss` (Inno Setup wizard that only collects answers).
- `scripts/`: dev helpers, `publish.ps1` (deploy a git checkout to
  C:\F7FIVE0), nightly backup.
- `.github/workflows/`: CI (pytest, web build, mobile tsc+jest) and Release
  (tag `v*` -> Setup.exe + zip on a GitHub release).

## Rules that matter

- Windows host. PowerShell 5.1 compatible scripts, ASCII only (5.1 misreads
  UTF-8 without BOM). Under `$ErrorActionPreference = "Stop"`, never
  redirect native stderr (`2>`); flip to Continue and check `$LASTEXITCODE`.
- Install folder ACL (`Set-InstallAcl` in `common.ps1`, run first by
  `install.ps1`): owner Administrators, no inheritance, Administrators and
  SYSTEM full, Users read/execute; `data\` and `logs\` drop Users and give
  the `-ServiceUser` account modify; `.env` is Administrators/SYSTEM plus read
  for the service account. Services run code from here, so never loosen it,
  and any rewrite of `.env` re-applies `Set-PrivateAcl $EnvFile` with the
  service account SID. Exception for Setup's own logs: the `logs\` folder gives
  Users read/list on the folder node only (no inheritance), and `install.ps1`
  grants Users read on `install-*.log` and `setup-summary.txt` so a non-elevated
  user can read them; service logs (`F7FIVE0-*.out/err.log`) stay private because
  the folder grant does not inherit to files.
  On an upgrade (the root is already owned by Administrators) `Set-InstallAcl
  -Upgrade` sets the owner on `data\` and `logs\` themselves only, not on every
  file inside: the art copies and transcode cache can make that walk slow.
  Every install step prints its clock time and how long it took.
- The stream gateway runs one uvicorn worker (in-process transcoder
  registry). It validates the HMAC signature before any DB lookup.
- Session-bound signed URLs (SEC-P1-2). Stream, HLS, art, subtitle, and
  download URLs are signed with the issuing session id (`sid`) and default to a
  4-hour TTL (`STREAM_URL_TTL_HOURS`). Each serve path verifies the HMAC first
  (no DB), then calls `app/services/signed_urls.py::session_authorizes`, which
  rejects a URL whose session is expired or explicitly revoked. The one subtlety
  is rotation: the web and native clients rotate their session on every ~15-min
  access-token refresh (old row gets `revoked_at` AND `rotated_at`). A session
  revoked *by rotation* still authorizes its already-issued URLs, so a 3-hour
  movie and a cast session keep playing across refreshes with no re-mint; only a
  real revoke (logout, password change, admin disable, reuse detection, all of
  which leave `rotated_at` null) or the 4-hour expiry kills a live URL. Starting
  new playback or a cast handoff calls `/api/stream/start` again and binds to
  the then-current session. When changing any signer, keep `sid` in both the
  HMAC payload and the query, and thread it through `_signed_query` so HLS
  sub-fetches stay bound. The 120 s access-token grace in
  `api/deps.py::current_user` follows the same rule: it applies only to a session
  revoked by rotation (`rotated_at` set). Logout, logout-all, password change,
  admin revoke or disable and refresh-reuse detection reject the next request at
  once, and each of them evicts the revoked sessions from the session cache after
  its commit (`evict_session_caches`). The cache entry carries `rotated_at`.
- Stream roots fail closed (SEC-P0-4). The gateway derives its allowed roots
  from the active library-folder configuration (the `libraries` table, else
  `LIBRARY_ROOT_*`) plus any `STREAM_ALLOWED_ROOTS`, and rejects any media
  path not under one of them (`ensure_under_roots`, case- and UNC-aware). With
  no roots configured it serves nothing; there is no "empty means allow
  everything" path. The only bypass is `STREAM_UNSAFE_ALLOW_ANY_PATH` (off by
  default, never written by Setup, for local dev only). Setup does not need to
  write `STREAM_ALLOWED_ROOTS`; the library folders supply the roots. The gateway
  is not the only reader of media paths: every other read, probe, extract or byte
  response (API download, streams, subtitles, stream start, lyrics and its `.lrc`
  sidecar, audio and marker analysis, podcast chapters) goes through the one
  helper `app/services/media_paths.py` (`resolve_contained_media_path`, which
  translates the stored path with `path_map` and applies the same roots, and
  `is_contained`; `stream.py` uses the same `allowed_roots` and `contain`). Never
  call `path_map.translate(mf.path)` and read the result. An outside path answers
  403 `path_outside_library_roots`. The *arr sync checks a path reported by
  Radarr, Sonarr or Lidarr before the first probe, never probes or stores a path
  outside the roots, and counts it in `SyncStats.files_refused`.
- HLS playlists are rewritten so every URI carries the signed query.
- NVENC is on only when it works. `NVENC_ENABLED=true` means an NVIDIA card,
  not a working encoder: the pinned ffmpeg needs a driver new enough for its
  NVENC SDK (ffmpeg 9.x wants 610+, and GeForce 10-series cards stay on the 580
  branch), and a refused encoder made every transcode exit -40 on 1.0.18 (the
  variant playlist answered 500, so AC3/DTS movies never played). Every NVENC
  decision reads `services/nvenc_check.py::nvenc_usable()` (one test encode per
  process through hwupload_cuda + scale_cuda + h264_nvenc, cached, one warning
  with ffmpeg's lines on a failure, then libx264 and one rung); never read
  `settings.nvenc_enabled` for that. The stream gateway runs the check at
  startup; a driver change is seen after a service restart. Tests: conftest
  stubs the probe to pass; `tests/services/test_nvenc_check.py` covers the
  failure. Setup writes `NVENC_ENABLED=true` only after the same encode passes
  (`Test-NvencEncode` in `common.ps1`; keep its argv in step with
  `nvenc_check.probe_args`), and `bin\ffmpeg.version` records the pinned ffmpeg
  so a new pin replaces the old binaries on the next Setup or update.
  The pinned ffmpeg is 8.1.1 for this reason; see the pinned downloads rule
  before moving it.
- Cast stream identity. A Cast receiver gets its own stream, never the sender's.
  `POST /api/stream/start` with `purpose: "cast"` adds a `c` part to the
  track-options token (`services/track_opts.py`, grammar `a<N>-s<N>-q<H>-c`), only
  when the start is a transcoded video (direct play and audio need no separate
  encode). The token is already in the HMAC payload, the transcode registry key,
  the cache dir (`{variant}_{o}`) and `_signed_query`, so a cast URL and a play URL
  for the same file sign, key and cache apart, and a URL without `c` signs exactly
  as before. `TrackOpts.empty` ignores the marker (it never changes ffmpeg's argv).
  `transcoder._opts_without_quality` keeps it, so the sibling kill in
  `get_or_start` never reaches across purposes (a quality switch inside one
  purpose still replaces its old encode), and `stream._variants_for` gives a cast
  stream ONE rung (the highest within the `q` ceiling) even with NVENC on: the
  receiver's player hops rungs on its own, and each hop used to kill the encode
  something else was still reading. Senders must mint a separate stream for the
  receiver and stop their own: the phone unmounts its `Video` while casting
  (`VideoPlayer.tsx`, pure rules in `mobile/src/cast/castHandoff.ts`; its own
  HLS playback is pinned to one rung by `video/rungPin.ts`), the web player
  stops hls.js loading (`components/Player.tsx`, `lib/cast-handoff.ts`). Both
  resume on disconnect at the receiver's last position mapped onto their own
  stream clock (an HLS stream's clock starts at its 10 s bucket). Never hand a
  receiver the sender's own stream URL.
- Tokens never reach the browser. Browser calls go through the Next BFF
  routes (`/api/session|library|stream|admin|art|requests/*`).
- Single origin: `frontend/proxy.ts` (formerly middleware) proxies `/stream/*` to the stream
  gateway, non-BFF `/api/*` to the API, and BFF paths to the API when the
  request carries a Bearer token or a signed `sig` query (native app).
  Users expose one port (3001) or one tunnel hostname.
- Trusted proxies (SEC-P1-1). Forwarded headers (`CF-Connecting-IP`,
  `X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto`) are honoured
  only when the direct peer is a trusted proxy: loopback is always trusted,
  plus any IP/CIDR in `TRUSTED_PROXIES` (the front door runs on this host over
  loopback, so Setup writes loopback and the default is fine). The one helper
  is `app/services/trusted_proxy.py`: `real_client_ip` drives the audit log and
  the login throttle (a direct LAN caller can't spoof its IP), and
  `forwarded_origin` feeds `api/stream.py:_base_url`, which accepts a forwarded
  host only from a trusted peer AND only if it passes the allowlist (the
  configured public/home host, loopback, or a private LAN literal), else falls
  back to `PUBLIC_URL`, then loopback. So a hostile `X-Forwarded-Host` never
  lands in a signed URL. On the web side, `frontend/lib/origin.ts` is the
  matching helper: redirects (`proxy.ts`, `app/download/android/route.ts`) and
  the cookie `Secure` flag (`lib/cookies.ts`) build origins through it instead
  of trusting a raw browser `Host` / `X-Forwarded-Proto`. Session cookies are
  still `Secure` only over real HTTPS, so plain-HTTP LAN installs can sign in.
  The Next proxy hop is the one place a browser could forge a client-IP header
  that then reaches a trusted (loopback) backend peer, because Next 16's proxy
  cannot read the client socket peer IP. The launcher `server-wrapper.js` (which
  every production web launch runs instead of `server.js`) stamps the real socket
  peer as `x-f7five0-peer` (overwriting any client value) and sets the
  `F7FIVE0_LAUNCHER` process signal a client can never forge. `frontend/proxy.ts`
  trusts the peer only when that signal is present (fail closed without the
  launcher, so the backend records loopback). A loopback peer is a local front
  door (cloudflared / Caddy / Tailscale terminating on this host over loopback):
  its `CF-Connecting-IP` / `X-Forwarded-For` pass through. A LAN-browser peer has
  its forgeable client-IP headers (`CF-Connecting-IP`, `X-Forwarded-For`,
  `X-Real-IP`, `Forwarded`) stripped and `x-forwarded-for` set to the real peer
  IP. The `TRUSTED_PROXY_SECRET` / Caddy `header_up` `X-F7five0-Proxy` stays as an
  extra signal (a trusted hop keeps its genuine client-IP headers). Loopback-peer
  trust means any local process can set client-IP headers, which is the same
  trust the backend already gives a loopback peer. `x-forwarded-host` /
  `x-forwarded-proto` are always set from the allowlisted origin, never the raw
  header. The pure helper is `frontend/lib/forward-headers.ts`.
- Web process env: the Next proxy runs in the Node runtime and reads
  `PUBLIC_URL` / `HOME_URL` / `APP_ALLOWED_HOSTS` at runtime via
  `lib/origin.ts`, so those redirects and the CSRF self-origin only stay on the
  public host when the web process actually has them. The service env never
  carried them, so `server-wrapper.js` reads them from the install-root `.env`
  at start (install.ps1 passes `F7FIVE0_ENV_FILE`; a real service-env value
  still wins). `remote-access.ps1` writes a new `PUBLIC_URL` to the same `.env`
  then restarts `F7FIVE0-Web`, so the restart picks it up. `origin.ts` allows a
  LAN machine name on its own (a single label like `mediabox`, or a `.local`
  name); any other dotted name goes in `APP_ALLOWED_HOSTS`. A hostile dotted
  `Host` is still rejected and never lands in a `Location`.
- Libraries: when a Radarr/Sonarr/Lidarr API key is set, that app owns the
  library (`services/sync.py`). Otherwise `services/scan_library.py`
  scans `LIBRARY_ROOT_*` folders. Never let both write the same library.
  Requests need Radarr/Sonarr; `/api/client/features` tells clients (it also
  reports `arr: {radarr, sonarr, lidarr}`).
- *arr settings (Admin > *arr card): never read `settings.radarr_*`,
  `settings.sonarr_*`, `settings.lidarr_*` or `settings.arr_webhook_secret`
  directly. Use `services/arr_settings` (`creds(app)`, `url(app)`,
  `api_key(app)`, `configured(app)`, `quality_profile_id(app)`,
  `root_folder(app)`, `webhook_secret()`). A value saved in Admin
  (`app_settings` keys `arr:<app>` and `arr_webhook_secret`) wins over `.env`
  per field, a blank saved value means use `.env`, and the cache is replaced on
  save, so no restart is needed. The admin endpoints (`api/admin_arr.py`, under
  `/api/admin/arr`) never return a stored key, only `has_key` and a masked tail.
  The card says that a key hands that library from the folder scan to the app.
  The webhook receiver takes the token as the `X-Arr-Webhook-Token` header or
  the Basic-auth password, never in the query string. Setup generates
  `ARR_WEBHOOK_SECRET` when it is blank (`install.ps1`, upgrades included; a
  non-blank value never changes).
- Admin > Scans is the one place to start and watch scans: Movies, TV, Music,
  Music videos, Podcasts (the folder scan of the podcasts library), Podcast feeds
  (Refresh feeds; not part of Scan all), with Scan all and a button per row. The
  Movies, TV and Music rows show the *arr sync's own progress when their app is
  set, so there is no separate "*arr sync" row. The rows
  come from the pure helper `frontend/lib/scans-rows.ts`. Music is driven by the
  folder scan when Lidarr is not set and by the Lidarr sync when it is, so music
  is always scannable. `POST /api/admin/library/scan?library=movies|tv|music`
  (repeatable) starts one folder library and answers 400 `library_not_scanned`
  for a library an *arr app owns; `POST /api/sync/run?app=<app>` syncs one app,
  and the *arr sync keeps its own status (`arr_sync_status`,
  `GET /api/admin/library/arr-sync`). Library folders keeps folder editing and
  NAS sign-in only.
  The *arr sync saves as it goes too: `sync.full_sync` commits every 25 items
  of an app (`sync.BATCH_SIZE`, at most 50) and at least every 5 s, then writes
  the app's entry in `arr_sync_status` (`done`, `total` known up front,
  `ready`, `missing`, `errors`, `refused`, `updated_at`; `scan_status.arr_set_app`),
  so movies appear while it runs, the count is real, and an app that raises loses
  only its open batch (status `failed` with the `done` it reached; the next app
  still runs). Never wrap the pass in one `db_session()`. The web row says "No
  progress since <time>" when a running app's `updated_at` is 5 minutes old.
  The folder scan saves as it goes: it commits every 25 items (`BATCH_SIZE`)
  and at the end of each library, so rows show up while it runs and a library
  that fails loses only its open batch (the others still run). Never wrap a
  whole scan in one `db_session()`, which commits only on exit. Its state is
  the `app_settings` key `folder_scan_status` (`services/scan_status.py`:
  `state` idle/running, `current_library`, per-library `seen`, `added`,
  `probed`, `missing`, `errors`, `last_error`), written at the start, at every
  batch commit and at the end. API startup turns a stale `running` into `idle`
  with an "interrupted" note, and one folder scan runs at a time. Admin starts
  and reads it with `POST` / `GET /api/admin/library/scan` (409 while running);
  any signed-in user gets only `GET /api/library/scan-state` (`running`,
  `finished_at`), which the empty library pages use. Enrichment
  (`schedule_enrich_*`) is scheduled only after the commit that holds the row:
  the scan and `sync.py` collect ids and hand them over once committed. After
  each folder scan `scan_library.schedule_catch_up` queues movies, artists and
  albums that have a TMDB/MusicBrainz id but no `metadata_synced_at`, spaced a
  second apart.
  Per-file errors in the music scan are isolated: every MBID read from a tag
  goes through `scan_library.normalize_mbid` (split on whitespace, `/`, `;`, `,`,
  keep the first valid UUID), and each file imports inside a savepoint so one bad
  file rolls back only itself, is recorded with its path and a short reason (no
  raw SQL), counted, and the library ends "finished with N errors", never failed.
  The music-videos scan (`scan_music_videos.py`) writes its own status through
  `scan_status.py` (sibling key `music_videos_scan_status`) with a file total
  counted up front and a running count, and Admin shows it with the same progress
  bar as the folder scan.
  Every per-file folder-scan error goes through `FolderScanStats.note_error(path,
  reason)`, which counts it, sets `last_error` and keeps `{path, reason}` in
  `error_items` (the first `ERROR_ITEMS_CAP` = 50); a library that raises adds
  one item with an empty path. `scan_status` writes `error_items` into each
  library's entry, and Admin > Scans lists them under the row (Show errors;
  `/admin/scans?show=<row>` opens it). Never add an `errors += 1` that skips
  `note_error`. An ffprobe failure reads `PROBE_FAILED`. In the music scan, a
  known file whose track would move into an album / disc / track number another
  track holds is linked to that track (`_slot_holder`), the same as a new file
  with that number, instead of breaking `uq_tracks_album_disc_track`.
- Artist aliases and merge: Admin can merge one artist into another
  (`services/artist_merge.py`). The source's name and MusicBrainz id are stored
  as an alias (table `artist_aliases`) that both `scan_library.py` and `sync.py`
  resolve through (`services/credits.py::resolve_artist`), so a rescan or *arr
  sync does not recreate the source. A merge record (`artist_merges`) backs an
  admin-only undo. `albums.credited_as` / `tracks.credited_as` keep the credited
  text. At scan time a "feat." / "ft." / "Featuring" credit attaches to the main
  artist; "&" and "And" are never auto-split.
  Merge also moves the source's music video releases and videos (they cascade
  with their artist, so a merge used to delete them); undo moves them back, with
  the release ids kept in `source_snapshot._moved_music_video_release_ids` (no
  migration). A release folder both artists have stops the merge (422) with
  nothing changed. The music videos scan (`scan_music_videos._upsert_artist`)
  files an artist folder under a merge alias, then the same name, then the one
  artist with the same `art_sources/names.py::match_key` folding ("Birthday
  Party" under "The Birthday Party"); two or more candidates make a new artist.
  Fix Match checks `_check_mbid_free` first: a MusicBrainz id another artist
  already holds answers 409 `already_matched` naming the holder, and the fix is
  Merge into... (also on the Music Videos artist page).
- Fix Match and art search go beyond *arr: the admin lookup
  (`api/admin.py`) searches MusicBrainz (artist, album) and TMDB (movie, series
  via `tmdb_key.get()`) with *arr optional, and `services/art_search.py` uses
  `services/art_sources` (TMDB, AudioDB, Deezer, iTunes) plus Cover Art Archive
  for albums. Each candidate carries a source tag and a small `preview_url`; one
  source failing still returns the others (a source that cannot answer becomes a
  "did not answer" note, never silence). A TMDB series match gets a TMDB-backed
  refresh so applying it does something without Sonarr.
  Artist and music video artist pictures work with no Lidarr: Deezer
  (`art_sources/deezer.py`, `api.deezer.com/search/artist`, no key, switch
  `DEEZER_ENABLED`) is the keyless artist image source. A hit must equal the
  library name after `art_sources/names.py::match_key` folding (accents, case,
  punctuation, "&" vs "and"; a leading "the" only when nothing matches without
  it), must have a real picture, and the most followed one comes first. TheAudioDB
  uses the free key `123`: the old key `2` is retired and TheAudioDB answers it
  with HTTP 404, which the adapter once swallowed as "no artist"; `audiodb.effective_key`
  still maps a `2` left in an old `.env` to `123`, an artist with a
  MusicBrainz id is looked up by `artist-mb.php`, and any HTTP failure raises
  `AudioDBError`. Never read `settings.audiodb_api_key` for a request without
  `effective_key` (the adapter does it).
- Artist art auto-fill (`services/artist_art_autofill.py`): an artist with no
  `artist` / `thumb` art row gets a picture from TheAudioDB (MBID or exact name)
  then Deezer, saved with `source_kind` `artist_auto`, which only this job
  writes. It is the weakest art there is, like the music-video `frame` grab: it
  never overwrites any existing art row (checked again after the download), and
  every other writer replaces it (the folder scan's sidecar import via
  `scan_library._SCANNER_SOURCES`, the *arr sync via `art._AUTO_SOURCE_KINDS`,
  and every admin upload / URL / search pick). Background job `artist_art_autofill`
  (scheduler): once after boot and queued after every folder scan and music videos
  scan (one job id, so it never stacks; a lock skips a run that overlaps). It
  walks artists in id order in batches, commits per artist, waits
  `ARTIST_ART_AUTOFILL_PAUSE_SEC` (2) after each artist it asked about, remembers
  artists nobody had a picture for in `app_settings` `artist_art_autofill_misses`
  for 30 days (a service error is not remembered, and 5 in a row stop the run),
  and a rerun creates nothing new. Off with `ARTIST_ART_AUTOFILL_ENABLED=false`.
- Artist bios come from Wikipedia through Wikidata. MusicBrainz artists carry a
  `wikidata` url-rel and almost never a `wikipedia` one (checked live on five
  artists), so `services/metadata/wikidata.py` follows MusicBrainz `url-rels` to
  the Wikidata entity, takes its English Wikipedia sitelink, and
  `runner.wikipedia_bio` fetches the page summary extract. `enrich_artist` keeps
  an existing bio when a lookup errors. Background job `artist_bios_backfill`
  (`backfill_artist_bios` in the runner, queued by the scheduler once after boot
  and after each folder scan, one job id so it never stacks, 0.5 s between
  artists, a miss is remembered as `not_found`, a service error is not, five in
  a row stop the run). MusicBrainz and Wikipedia calls use the project
  User-Agent and at most one request a second. The artist page shows the bio in
  the right side of the hero (clamped, More / Less); Home shows a one or two
  sentence excerpt (`services/bio_excerpt.py`, API field `artist_bio_excerpt` on
  album detail) when the featured pick is an album with an artist bio.
- Podcasts (release 1.0.11). `LibraryKind` and `library_folders.KINDS` have
  `podcasts`; its folders are stream roots through the same `libraries` table path
  (`ensure_under_roots`), never a bypass. Tables: `podcasts` (feed or local show),
  `podcast_episodes` (unique per show and guid), `podcast_subscriptions` and
  `podcast_episode_progress` (both per user; one user never reads another's),
  migration `0028_podcasts` (it adds the `podcasts` library_kind and
  `podcast_episode` media_kind values; downgrade leaves them, PostgreSQL cannot
  drop an enum value). Every outbound podcast fetch (feed, chapters JSON,
  enclosure download, enclosure relay, show art) goes through
  `services/net_guard.py`, which also holds the art SSRF check (`art.fetch_url_bytes`
  uses its `open_stream` too, with no loop of its own): on the first request and on
  every redirect hop (at most `MAX_REDIRECTS` = 5) it resolves the host once,
  refuses every address that is not globally routable (`not is_global`, so
  loopback, private, link-local, reserved, unspecified, multicast and the CGNAT /
  Tailscale range 100.64.0.0/10 are all out; an IPv4-mapped IPv6 address is judged
  as the IPv4 address inside it) and then dials only those checked addresses
  through a pinned httpcore backend, so a rebinding name cannot change where the
  connection goes. The URL, the Host header and the TLS server name stay on the
  hostname, so certificate checks are unchanged. Guarded clients set
  `trust_env=False`, so a proxy in the service environment cannot bypass the
  check. `_transport_override` still replaces the network in tests, behind the
  address check. It reads bodies as a stream and stops at the caller's cap
  (feed 20 MB, chapters 2 MB, OPML upload 1 MB, search answer 2 MB), uses 30 s
  connect and read timeouts and the User-Agent `F7FIVE0/<version> (+project URL)`.
  Never fetch a feed-supplied URL any other way. Feeds are parsed by feedparser,
  plus a strict defusedxml pass for the `podcast:` tags; a feed that declares XML
  entities is refused before parsing. Descriptions, titles and chapter titles are
  stored as plain text (`services/podcasts/feed.py::plain_text`: tags and
  script/style removed, entities unescaped); never store or render feed HTML, and
  chapter `img` / `url` are kept only when they are http(s). The browser never
  talks to a publisher: `POST /api/podcasts/episodes/{id}/stream` mints a
  session-bound signed URL (action `podcast`, SEC-P1-2 rules) for
  `/stream/podcast/{episode_id}`, which serves the server file under the stream
  roots with Range, else relays the publisher enclosure with Range passed
  through, nothing written to disk, the guard on every hop, and 415 for anything
  that is not audio (`audio/*`, or an octet-stream with an audio extension). It
  takes only an episode id. The CSP `media-src 'self' blob:` stays as it is.
  Podcast Index search uses `services/podcastindex_key.py`, which mirrors
  `tmdb_key`: the Admin-saved `{key, secret}` (`app_settings` `podcastindex_api`)
  wins over `PODCASTINDEX_API_KEY` / `PODCASTINDEX_API_SECRET`, cached per process
  and refreshed on save; read it only through `podcastindex_key.get()`. Search
  falls back to Apple's iTunes Search API with no key. The secret is never
  returned (the API says `secret_set`), never logged, never in an exception
  message, and the signed headers are never logged. Played = within 30 s of the
  end or past 95 percent, whichever comes first, and never without a known length
  (`services/longform.py`, `frontend/lib/longform.ts`, `mobile/src/player/
  longform.ts`: keep the three in step; they carry no podcast-only names so
  audiobooks can reuse them); skip is back 15 s and forward 30 s; speed is the
  per-user view pref `podcast_speed` (0.5 to 3.0). Progress is per user:
  `PUT /api/podcasts/episodes/{id}/progress` every 15 s while playing and on pause
  and end, buffered offline on the phone (`flushBuffer.ts`, one entry per
  episode). Every save carries `recorded_at_ms` (when the device read the
  position) and a `client` label; the server keeps it as
  `client_recorded_at` (migration 0029), ignores a save taken before the stored
  one (a late retry or an offline replay never moves the place back; a clock
  more than 120 s ahead is held to now + 120 s), and logs one
  `podcast_progress saved|ignored` line per save. Marking played or unplayed
  also stamps it. On the phone the saves come from the playback service
  (`player/service.ts` native events through `podcastProgress.ts`
  `podcastSaverBridge`), never a React effect or the `useProgress` hook, and only
  for the episode the native player has loaded; a save that reaches the server
  clears older buffered saves for that episode, and the buffer also sends when
  the app comes to the front. Feed refresh: a scheduler job every `PODCAST_REFRESH_MINUTES` (60)
  for shows with a subscriber, conditional GET (`ETag` / `Last-Modified`), upsert
  by guid (enclosure URL when there is none), a failed fetch keeps the old
  episodes and sets `last_error`; its state is `app_settings`
  `podcast_refresh_status`, written through `scan_status.py` (`pr_*`) and reset on
  startup if stale. A new episode published after a subscription with
  auto-download on queues a server download. Server downloads
  (`services/podcasts/download.py`) go to the first reachable podcasts folder as
  `<folder>\<show>\<YYYY-MM-DD> <title>.<ext>` through `.part` then a rename,
  with Windows-safe names; `DELETE /api/admin/podcasts/episodes/{id}/download`
  removes only files with `downloaded_by_f7five0` and only under the library
  roots. The folder scan reads the podcasts library (one subfolder per show, one
  audio file per episode; a file already linked to an episode is matched by path
  and never duplicated). There is no storage cap: Admin shows what downloads use
  and the free space on each podcasts folder's drive, and `services/reminders.py`
  raises a banner below `PODCAST_FREE_SPACE_WARN_GB` (10). OPML import
  (`defusedxml`, 1 MB) and export are per user. Video enclosures are listed with
  "Video podcasts aren't supported yet" and never played. The Android Podcasts tab
  is phone only: `mobile/src/screens/tabs.ts` lists the TV tabs and the TV layout
  hides every other route. The phone player switches
  react-native-track-player to jump back 15 s / forward 30 s while an episode
  plays (`player/setup.ts::setPlayerMode`) and never pushes an episode to the
  shared music queue.
- Audio saved while it plays (phone): `mobile/src/download/autoCache.ts` (pure
  policy) and `DownloadProvider` (files under `autocache/`, list in AsyncStorage
  `mh:autocache`, its own one-at-a-time loop apart from Downloads). Every podcast
  episode played from the server is saved, and a music queue saves the playing
  track and the next two. Once an episode's file is saved the player switches to
  it at the current place (the podcast saver is suspended across the switch); a
  later queue track is swapped for its file; the playing music track is never
  switched. Saved copies are not Downloads: the Download button keeps one for good
  and moves the saved file instead of fetching it again. A saved episode goes once
  it counts as played, anything goes 7 days after it was last played, nothing goes
  while the player has it loaded (`setAudioInUse`), and saving pauses below 1 GB
  free. On by default; the switch and the list are on Account > Downloads
  ("Saved while playing"), setting `autoCacheAudio`. `localPathFor` returns a
  download, else a saved copy.
- Auth events: `auth_events.event` is `String(64)` and PostgreSQL enforces it
  (SQLite does not, so a long event passed every test and answered HTTP 500 on
  Admin > Users > Disable). Every event string is built in
  `services/auth_events.py`, and `record_auth_event` is the only writer. It runs
  in a SAVEPOINT and never fails the request. `test_auth_events.py` checks every
  builder and every literal against the column length, so a new event that
  does not fit breaks a test. Never build an event inline.
- Sign-out only on a real 401 from the refresh call. A 5xx, a timeout or a
  dropped connection during token refresh is "try again" (two retries, 0.5 s
  then 1.5 s) and then keeps the session. The decision is the pure helper
  `decideRefresh` in `frontend/lib/refresh-outcome.ts` and
  `mobile/src/api/refreshOutcome.ts`; the web refresh route clears cookies only
  for a 401 from the API. Do not add another path that clears a session on a
  non-401.
- Library folders: several per library (`app/services/library_folders.py`).
  Source is the `libraries` table once Admin > Library folders saves (then for
  every library), else `LIBRARY_ROOT_*` split on `;`. TV and music merge
  across folders, and movies merge within a library: the same movie (TMDB tag,
  or title and year) in two folders of one library is one movie with two
  `media_files` (versions; `scan_library._match_movie`), and
  `movie_versions.merge_twins` runs after every folder scan to fold twins older
  scans made. Two libraries never merge: there the second entry copies
  details/art since `tmdb_id` is unique. Movie APIs list `media_files` best
  version first (`version_pick.sort_versions`), so a client that plays
  `media_files[0]` plays the default version. An unreachable folder
  is skipped and its files keep their state; removing a folder in Admin marks
  its files missing.
- NAS sign-in: the services run as LocalSystem, which has no account on a NAS,
  so a UNC library share (`\\server\share`) can't be read until an admin enters
  a Windows sign-in for that server in Admin > Library folders.
  `app/services/nas_auth.py` is the one place this lives. Sign-ins are per
  server (`\\fuegonas` keyed as `fuegonas`, lowercased); one sign-in covers
  every share on that server. The password is encrypted with Windows DPAPI at
  machine scope (`CryptProtectData` with `CRYPTPROTECT_LOCAL_MACHINE`) and kept
  in `app_settings` under `nas_credentials`; it is never stored in `.env`,
  logged, returned to the browser, or written in plaintext. Shares are
  connected with `WNetAddConnection2W` using no local name, so no drive letter
  is ever mapped; a change cancels the existing connection first (avoids error
  1219). Windows scopes one set of credentials per server per logon session, so
  each process connects for itself: `nas_auth.ensure_all()` runs at API startup
  and stream-gateway startup, before every folder scan, in the Admin folder
  status check, and as a one-shot retry in the stream file-open path on a UNC
  error. Machine-scope DPAPI means any local process can decrypt the secret,
  the same trust boundary as `.env` and the DB password already on this host.
  Off Windows the endpoints answer 501 and `ensure_all()` is a no-op.
- TMDB key: always read it with `services/tmdb_key.get()` (Admin-saved key in
  `app_settings` wins over `TMDB_API_KEY`; cached per process, refreshed on
  save). Never read `settings.tmdb_api_key` directly. Admin reminder banners
  come from `services/reminders.py`.
- Logging: no secrets in logs. TMDB takes its key as `api_key=` in the URL and
  httpx logs request URLs at INFO, so `app/log_redact.py` `install()` runs right
  after `logging.basicConfig` in `main.py`, `stream.py` and every CLI command.
  It holds `httpx` and `httpcore` at WARNING and puts `RedactApiKeyFilter` on
  the root handler, which rewrites `api_key=<value>` and `token=<value>` (the
  DuckDNS update URL) to `***` in every record (message, arguments and traceback text). A new entry point must call
  `install()`; never log a URL or request that carries a key some other way.
- Scanner-imported art uses `source_kind` `local` or `tmdb`; admin-set art
  (`upload`, `url`, ...) is never overwritten. Weak automatic art (`frame`,
  `artist_auto`) is replaced by the scanner's own art.
- Art caching and size copies: every art save goes through
  `services/art.py::save_upload_bytes`, which also writes 300 px and 600 px
  WebP copies (`write_art_copies`). `GET /api/art/...` takes `w=300` or `w=600`
  (anything else serves the original), builds a missing copy on demand, and
  gives each size its own ETag. `Cache-Control` stays `private, max-age=31536000,
  immutable`; the `?v=<set_at>` key changes the URL when art changes. The web
  route (`app/api/art/[...path]/route.ts`) passes `Cache-Control`, `ETag` and
  `If-None-Match`/304 through, so never cap it with its own max-age. Grids and
  rails ask for `w=300` (`lib/art-url.ts`, `resolveArtUri` on the app). A one-time
  job (`backfill_art_copies`, run by the scheduler after boot) builds copies for
  older art and is safe to rerun. Art is private: Cloudflare must not cache it.
- Mix art: all 11 mixes on the Mixes page (`random`, `recently-added`,
  `continue-listening`, `most-played`, `never-played`, `recently-played`,
  `artist-random`, `by-year`, `by-decade`, `by-genre`, `artist-radio`) are art
  kind `mix`, role `cover`, with a fixed uuid5 id per key. The first four ids
  shipped first and must never change. Admin sets or resets a picture from the
  mix cards (the Home rail shows the first four); with no override the web shows
  the static default in `frontend/public/mix/<key>.svg`, one per key. Unknown mix
  keys are rejected. Mixes page cards are small (picture 112px, card under
  300px); Home rail cards use `.playbill.compact`.
- Frame-grab thumbs: when a music video has no thumb art, the music videos scan
  grabs one frame with ffmpeg (about 10 percent in) and saves it as
  `music_video` / `thumb` with `source_kind` `frame`. It runs in the scan, never
  in the stream worker. Any other art replaces a frame grab and is never
  replaced by one. Artists get the same treatment from the artist art auto-fill
  job (`source_kind` `artist_auto`, see the Fix Match and art search bullets).
- Movie genres: `enrich_movie` (`services/metadata/runner.py`) saves the TMDB
  genre names to `movies.genres`; it used to leave them to the Radarr sync, so
  installs without Radarr had none and the Movies Genre row showed only All. The
  job `backfill_movie_genres` fills movies that have a TMDB id and no genres
  (batches of 25, a short pause after each lookup, a failed lookup is retried on
  the next run, a second run saves nothing). The scheduler runs it after boot,
  after each folder scan and when a TMDB key is saved.
- Content-Security-Policy `img-src` (`frontend/lib/security-headers.ts`) allows
  `https:`: the art picker shows candidate previews straight from TMDB, iTunes,
  Cover Art Archive and TheAudioDB, and the old allowlist blocked all of them
  (blank tiles). Art candidates carry `preview_url` for the tile and `url` for
  the full image the admin's pick downloads.
- `--bg-2` is not a design token (the v3 tokens define `--bg` and
  `--surface-1..3`), so `background: var(--bg-2)` paints nothing. Use
  `var(--surface-2, #181818)` for an opaque panel. Batch 8 swept the last users
  out of `frontend/`; `git grep bg-2 -- frontend` should stay empty.
- Migrations go through Alembic. Keep revision ids stable: existing installs
  upgrade through them. Register new models in `app/models/__init__.py`.
- Migration data steps bind with the real column types. The lightweight
  `sa.table(...)` / `sa.column(...)` defs a data step uses must give every id,
  `*_id` and `ref_id` column a uuid type: `postgresql.UUID(as_uuid=False)
  .with_variant(sa.String(36), "sqlite")` (`_UUID` in 0030 and 0031). Never
  `sa.String`: psycopg binds it as `::VARCHAR`, and PostgreSQL refuses a varchar
  for a uuid column (`DatatypeMismatch`) and has no `uuid = varchar` operator.
  Not `sa.Uuid` either: on SQLite it stores 32-char hex and misses the dashed ids
  the tests hold. PostgreSQL enum columns (`media_files.kind`, `scan_state`,
  `libraries.kind`) have no `enum = varchar` operator, so compare them as
  `sa.cast(col, sa.String) == "..."`. 1.0.17 failed every upgrade with library
  rows at 0030 this way; the SQLite tests could not show it. Any migration with
  a data step needs a PostgreSQL upgrade test with real rows in the tables it
  reads: extend `tests/test_migration_pg_upgrade.py` (opt-in on
  `F7FIVE0_PG_TEST_URL`, it makes and drops its own database, refuses `f7five0`)
  and run it before the release, plus an upgrade of a scratch restore of a real
  database when one is at hand.
- Config comes from `.env` at the install root via pydantic-settings. New
  settings need a default, an `.env.example` entry, and (if setup should
  write it) a line in `install.ps1`.
- Signing secrets. In production (`ENVIRONMENT=production`) `config.py` refuses to
  start when `JWT_SECRET` or `STREAM_HMAC_SECRET` is empty, contains `CHANGE_ME`,
  is under 32 characters, or equals the other one (`secret_problems`; the message
  says how to make one and never prints the value). Development and tests only
  warn. `.env.example` ships both blank with the generate command. Setup fills a
  blank or `CHANGE_ME` value in an existing `.env` (`Merge-EnvFile` fill-when-blank
  list: `ARR_WEBHOOK_SECRET`, `JWT_SECRET`, `STREAM_HMAC_SECRET`), never changes a
  real one, and warns about a weak real one (`Get-EnvSecretProblems`).
- Single-use auth transitions are conditional updates, never read-then-write:
  refresh rotation claims the session with `UPDATE sessions ... WHERE revoked_at IS
  NULL RETURNING id`, the grace path with `WHERE grace_used = false`, and a WebAuthn
  challenge with `WHERE consumed_at IS NULL`. The loser of a race takes the reuse
  path (every session revoked, 401) and never mints a second successor.
  `tests/test_pg_concurrency.py` runs real concurrent requests and is opt-in:
  set `F7FIVE0_PG_TEST_URL` to a scratch PostgreSQL database at alembic head (never
  the live one). Run it when touching these paths; SQLite cannot show a race.
- Login throttle (`services/login_throttle.py`): `Retry-After` is the real time
  until enough of the oldest failures in each blocked dimension leave the 15-minute
  window, so waiting it out and signing in works. A blocked attempt is not
  recorded, so hammering never pushes the time later. Check-and-record is
  serialized per username with `pg_advisory_xact_lock` on PostgreSQL (`lock_username`,
  no-op on SQLite), for password and passkey sign-in. The web BFF
  (`/api/session/login`, passkey verify) forwards `Retry-After`; the helpers
  `frontend/lib/login-errors.ts` and `mobile/src/api/throttle.ts` turn it into
  "Too many attempts. Try again in N minutes." (the web page counts down, the phone
  maps 429 to `LoginThrottledError`). The raw `too_many_attempts` code is never shown.
- Backend dependency lock (SEC-P0-1): `backend/requirements.txt` holds loose
  direct ranges; `backend/requirements.lock` is the exact, hash-pinned
  resolution CI and the installer consume with `pip install --require-hashes`.
  Never install the backend from `requirements.txt` in CI or Setup. To bump a
  dependency: edit `requirements.txt`, then regenerate the lock with
  `uv pip compile --universal --generate-hashes --python-version 3.12
  --output-file requirements.lock requirements.txt` (run uv from a throwaway
  venv or `uvx`/`pipx`, never add it to the runtime deps). The lock MUST be
  `--universal`: CI runs on Linux and Setup on Windows, so the lock has to
  carry platform-specific deps (for example `uvloop` on Linux, `colorama` on
  Windows) with their env markers, or `--require-hashes` fails on the other
  platform. Run pytest after. CI runs `pip-audit` against the lock through
  `scripts/pip_audit_gate.py`; any advisory it finds must be fixed or listed
  (with a reason and an expiry on or before 2027-01-06) in
  `backend/pip-audit-exceptions.txt`, or CI fails. Every `Image.open` in
  `backend/app` must pass an explicit `formats=` allowlist so Pillow never
  selects a parser outside JPEG/PNG/WEBP.
- npm audit gate. `scripts/npm_audit_gate.mjs <frontend|mobile>` runs
  `npm audit --omit=dev --json` and fails CI (both the web and the mobile job, after
  `npm ci`) on any high or critical advisory not listed, unexpired, in
  `frontend/npm-audit-exceptions.json` or `mobile/npm-audit-exceptions.json`. An
  entry has an advisory id (or a package), a reason, a scope (`runtime` = ships in
  the app, `build` = tooling on the build machine) and an expiry on or before
  2027-01-06. Expo's build tools (Metro, the Expo CLI, Jest) are in `dependencies`,
  so their advisories sit in the mobile file as `build` exceptions; they retire with
  the Expo SDK upgrade. Never take npm's suggested Expo downgrade, and an `overrides`
  entry must be proven with `npx expo export --platform android` (an `image-size`
  2.x override broke the Metro bundle).
- Pinned installer downloads (SEC-P0-2): every file Setup fetches by a direct
  URL is pinned in `installer/downloads.manifest.psd1` to an exact version, an
  immutable URL (never a "latest" or rolling URL), and its SHA-256. Entries now:
  `node`, `ffmpeg`, `python`, `postgresql`, `vcredist`, `nssm` (used by
  `install.ps1`), and `cloudflared`, `caddy`,
  `tailscale` (used by `remote-access.ps1`). The scripts read specs with
  `Get-DownloadSpec` (in `common.ps1`) and pass Url + Sha256 (+ Publisher) to
  the `Download` helper, which REQUIRES a hash, verifies it with `Get-FileHash`,
  and on mismatch removes the file and throws. Signed binaries (cloudflared exe,
  Tailscale MSI) also carry `Publisher`; `Download` then requires a Valid
  `Get-AuthenticodeSignature` whose subject contains it. Caddy ships as a zip
  (GitHub has no bare Windows exe), so `remote-access.ps1` extracts `caddy.exe`
  after the hash check. Python, PostgreSQL, the VC++ runtime and NSSM are
  pinned too, and a fresh install runs no third-party installer for Python or
  PostgreSQL (PR #28: a fresh install went from about 20 minutes to 8 on the
  FuegoTest VM). Python (`python`) is the official NuGet `python` package
  (`api.nuget.org/.../python.<ver>.nupkg`, a zip with no signature of its own):
  `install.ps1` unpacks its `tools\` into `runtime\python` with `Expand-Zip` and
  then requires a Valid signature on `python.exe` whose subject contains
  `InnerPublisher` (`Python Software Foundation`); the venv is built on it.
  PostgreSQL (`postgresql`) is EnterpriseDB's
  `postgresql-16.16-2-windows-x64-binaries.zip` (not signed; the SHA-256 is the
  guarantee): only `pgsql/bin`, `pgsql/lib` and `pgsql/share` are unpacked into
  `runtime\pgsql`, `initdb` (UTF8, scram-sha-256, password from a temp
  `--pwfile`, saved first in `data\postgres-superuser.txt`) makes
  `data\pgdata`, and `pg_ctl register` makes the service `F7FIVE0-Postgres`
  (NETWORK SERVICE, Modify on `data\pgdata` only, `listen_addresses =
  '127.0.0.1'`, port 5432 or the next free one, written into `DATABASE_URL`).
  F7FIVE0-API and F7FIVE0-Stream depend on it. Every new install uses its own
  cluster, even next to another PostgreSQL, so the wizard has no PostgreSQL
  password page. `Get-PgPlan` (`common.ps1`, Pester in
  `installer\tests\fast-install.Tests.ps1`) decides: an upgrade of an install
  from 1.0.24 or older (system EDB PostgreSQL, venv on a system Python) keeps
  both and touches nothing; a `data\pgdata\PG_VERSION` means the own cluster
  exists, so initdb never runs over it (a folder without it is moved aside
  with `Move-PgDataAside`), and a new pinned build only replaces the binaries.
  `update.ps1` and the backup script find `pg_dump` through `Find-PgBinDir`
  (`runtime\pgsql\bin` first, then Program Files); `uninstall.ps1` removes the
  service. The binaries need the VC++ 2015-2022 x64 runtime (`vcredist`,
  Microsoft's versioned download that winget-pkgs pins, Publisher
  `CN=Microsoft Corporation`), installed `/install /quiet /norestart` only when
  `Test-VcRuntimeNeeded` says it is missing or older than `MinVersion`. Zips
  (Node, FFmpeg, NSSM, Python, PostgreSQL) unpack with `Expand-Zip`
  (`%SystemRoot%\System32\tar.exe`, falls back to `Expand-Archive`);
  `download-verify.ps1` fails if `install.ps1` calls `Expand-Archive`. NSSM is
  the nssm.cc `nssm-2.24-101-g897c7ad.zip` (`win64\nssm.exe` to `bin\`; an
  nssm.exe already on PATH is reused). Setup never calls winget: under
  `winget install jonfuego.F7FIVE0` an inner winget install waits on the outer
  one forever, and `download-verify.ps1` fails if install.ps1 calls winget
  again. To pin something winget used to install, take the exact file the
  winget-pkgs manifest pins. The bundled APK is not in the manifest.
  `Format-WingetLine` (`common.ps1`, test `installer\tests\winget-line.ps1`)
  still formats any winget output: progress bars and bare spinners are dropped
  and a repeated status prints once. The
  offline logic test is `installer/tests/download-verify.ps1` (no network: it
  serves a fixture over `file://`); keep it green. `build-dist.ps1` copies the
  manifest into `dist/installer` so releases carry it.
  Refreshing a pinned download: (1) pick the exact new version and its immutable
  URL (a versioned path, not a "latest"/rolling one); for FFmpeg use gyan.dev's
  versioned `packages/ffmpeg-<ver>-essentials_build.zip` (it keeps only the
  latest patch; an older one is GyanD's tagged GitHub release
  `github.com/GyanD/codexffmpeg/releases/download/<ver>/...`, the same file),
  and only after the NVENC test encode passes on a GeForce 10-series card on the
  580 driver branch (8.1.2 and 9.x fail there; 8.1.1 is pinned), for cloudflared the
  tagged `releases/download/<tag>/...` URL, for Caddy the tagged GitHub
  `caddy_<ver>_windows_amd64.zip`, for Tailscale the versioned
  `tailscale-setup-<ver>-amd64.msi`, for Node the `dist/v<ver>/...` zip.
  (2) Compute the hash from the real file:
  `(Get-FileHash -Algorithm SHA256 <downloaded-file>).Hash`. Prefer downloading
  the exact file; a vendor-published `.sha256`/SHASUMS is an acceptable source
  if it matches. (3) For a signed exe/msi confirm
  `(Get-AuthenticodeSignature <file>).Status` is `Valid` and copy the
  SignerCertificate Subject CN into `Publisher`. (4) Update Version, Url,
  Sha256, Publisher in `downloads.manifest.psd1`, then run
  `powershell -File installer\tests\download-verify.ps1` and parse-check the
  installer scripts.
- Setup installs for home use only and never waits on a person. Remote access
  is set up afterwards from Admin > Remote access: the API writes
  `data/remote-access/request.json` and starts the `F7FIVE0-RemoteAccess`
  scheduled task (SYSTEM, on demand, startable by the service account), which
  runs `installer/remote-access.ps1 -FromRequest` and reports through
  `status.json` / `run.log` (`backend/app/services/remote_access.py` is the
  other side). The helper treats the request as untrusted input. Methods:
  Tailscale Funnel; a named Cloudflare tunnel run by its own NSSM service
  `F7FIVE0-Tunnel` (never touch a pre-existing `Cloudflared` service). One
  tunnel per install: the name is `f7five0-<computer name>` (lowercase), saved
  as `CLOUDFLARE_TUNNEL_NAME` in `.env` and reused on reruns by that install
  only; an install that already runs a tunnel (found from its own
  `cloudflared\config.yml`) keeps it. Setup never fetches credentials for a
  tunnel that has active connectors (`cloudflared tunnel info`) and stops with a
  clear message, and after `route dns --overwrite-dns` it checks where the
  record points and fails if it is another tunnel (cloudflared exits 0 and
  says "already configured to route to your tunnel <id>" without moving it).
  The pure decisions live in `installer/tunnel-logic.ps1` with Pester tests.
  The other methods are a dashboard tunnel token (same service) and Caddy
  (`F7FIVE0-Proxy`, automatic HTTPS, optional DuckDNS name). Never
  offer plain-HTTP port forwarding. The result lands in `.env` as `PUBLIC_URL`;
  the helper restarts API and Web, and clients read it from
  `/api/client/features`.
  `install.ps1 -RemoteAccess <method>` and `remote-access.ps1 -Method` are the
  console (advanced / recovery) paths.
  DuckDNS is refreshed by the API, never by a scheduled task: a hidden
  PowerShell window calling a web URL every 5 minutes is what Defender flagged as
  `Trojan:Win32/Commando.A!ml`, and the task kept the token in plain text.
  `Setup-PortForward` does one update in-process, then saves `DUCKDNS_DOMAIN`
  (subdomain only) and `DUCKDNS_TOKEN` to the private `.env` with `Set-EnvKey`
  (every other method, and off, writes both blank; a rerun for the same name with
  no new token keeps the saved one). The scheduler job `duckdns_refresh` (every 5
  minutes, first run 20 s after boot) exists only when both are set and calls
  `services/duckdns.py`, which sends the User-Agent, treats a body of `OK` as
  success and stores `{checked_at, ok, error}` in `app_settings` `duckdns_status`.
  It never logs the URL or token and keeps exception text out of the status.
  Never add a `Register-ScheduledTask`, `Start-Process` or any new script host
  for this. `Disable-Other` still removes an old `F7FIVE0-DuckDNS` task, and
  `install.ps1` migrates one on upgrade: `Get-DuckDnsFromTaskArgs` (`common.ps1`,
  tested by `installer\tests\duckdns-migrate.ps1`) reads the domain and token out
  of the task arguments, they go to `.env` only where blank, `.env` gets
  `Set-PrivateAcl` again, then the task is unregistered. The token is never printed.
- Path mappings (Admin > Library folders). Radarr, Sonarr and Lidarr report files
  on a drive letter (`N:\Movies\...`) that is mapped only in someone's Windows
  login; the services run as LocalSystem and cannot see it, so the files end
  `missing` or `refused` and the library looks empty. An admin adds a mapping
  (`N:` is `\\fuegonas\The Hive`) in Admin without editing `.env` or
  restarting. They live in `app_settings` key `path_mappings`
  (`services/path_mappings.py`, endpoints in `api/admin_path_mappings.py` under
  `/api/admin/path-mappings`: list, add, `DELETE ?src=N:`, and `/arr-roots`).
  `path_map.translate(path, db)` merges them over `PATH_REWRITE_RULES` from
  `.env` (Admin's win). The API and the stream gateway are separate processes,
  so each reloads the saved mappings every 3 s (`_DB_TTL_SEC`); Admin's save
  also drops this process's cache. Pass the caller's `db` to `translate` when
  there is one: without it the lookup opens its own session, and only on
  PostgreSQL (the SQLite test database shares one connection, so a second
  session closing would roll the caller's work back). Saving a mapping rewrites
  the stored `media_files.path` values that start with the drive, in place, so a
  row keeps its id and with it its watch progress and history; if the new path is
  already a row, the two are merged and the history is kept
  (`path_mappings.rewrite_existing`). `/arr-roots` asks each *arr for its root
  folders and checks each translated path with `os.path.isdir` from the API
  process (after `nas_auth.ensure_all`); Admin warns on one it cannot open and
  Needs attention lists it. The sync records, per app, the drive letter most of its
  missing files are on when this process cannot open that drive
  (`missing_drive`, `missing_drive_count` in `arr_sync_status`, only at half or
  more of the missing files), and the Scans row says "2,662 files on N:, a drive
  letter the F7FIVE0 service can't see" with a link to the mappings.
- Setup maps the drive letters your *arr apps use (`install.ps1` step "Mapping
  network drives for Radarr, Sonarr and Lidarr", decisions in
  `installer/pathmap-logic.ps1`, Pester tests in
  `installer/tests/pathmap-logic.Tests.ps1`). Setup runs in the installing
  user's login, where `N:` exists, so for each *arr app that has a key in
  `.env` it asks `/api/v3/rootfolder` (Radarr, Sonarr) or `/api/v1/rootfolder`
  (Lidarr), finds what each drive-letter root points at (`Get-SmbMapping`, then
  `net use`, then `HKCU:\Network\<letter>\RemotePath`, which still answers when an
  elevated Setup cannot see the connection), and saves `PATH_REWRITE_RULES` in
  `.env` (then `Set-PrivateAcl` again). A UNC root needs nothing, an existing
  rule for a letter is kept and never duplicated, a letter that is not a network
  drive is left alone with a log line, and an *arr app that does not answer adds a
  log line and nothing else: the step never fails the install. Each mapping
  written is listed in `logs\setup-summary.txt`. It cannot see an app saved only
  in Admin (the database) or a drive mapped by another Windows account; Admin >
  Library folders > Path mappings covers those. New installer files go in
  `build-dist.ps1`.
- Updates: Admin > Updates updates the server from the latest GitHub release
  or an uploaded Setup (`backend/app/services/updates.py`,
  `installer/update.ps1`). Setup records the installed version in
  `<install>\version.json` (`install.ps1`, from the `appVersion` the Inno script
  passes); `services/server_version.py` reads it (fallback `0.0.0-dev`) and
  `/api/health` reports it. Once a day the scheduler (and "Check now") asks
  `api.github.com/repos/jonfuego/F7FIVE0/releases/latest` with no token, skips
  drafts and prereleases, and stores `{checked_at, latest, notes, setup_url,
  sums_url, error}` in `app_settings` `update_check`; a network error is stored,
  never raised. Admins get a badge on the Admin link when `latest` is newer.
  The stored answer can be a day old, so "Update now" asks GitHub again
  before it installs (`updates.begin_apply`), and falls back to the stored
  answer only when GitHub can't be reached. Updates are not cumulative: each
  release's Setup is a full installer, so a server can jump from any version to
  the latest.
  Nothing installs itself: the API verifies the Setup, writes
  `data/updates/request.json {id, setup_path, sha256, version, source}`, and
  starts the SYSTEM scheduled task `F7FIVE0-Update` (startable by the
  `-ServiceUser` account, like the Remote access task), which runs a copy of
  `update.ps1` kept in `data/updates/run` because Setup replaces the install
  folder mid-run. Two ways in, nothing else. (1) A release download: https only,
  hosts `github.com`, `objects.githubusercontent.com` and
  `release-assets.githubusercontent.com` (checked on every redirect), a size
  cap, and the Setup's SHA-256 must equal its line in the release's
  `SHA256SUMS.txt`; a release with no checksums is shown, never installed. (2) An
  uploaded Setup: the admin's own password again (header, checked before the file
  is read; five wrong tries lock it for 15 minutes), a PE exe under the cap, and
  either its SHA-256 equals the `F7FIVE0-Setup-<v>.exe` line of the published
  release for the version in the exe's own version info (not its name), or it
  has a Valid Authenticode signature whose signer subject equals
  `UPDATE_SIGNER_SUBJECT` (empty turns that off; until releases are signed only
  the first applies, and unsigned test builds are refused by design). Never the
  same or an older version (a prerelease sorts below its release): the API and
  the updater both refuse. The updater copies the Setup into `run\` (Admins and
  SYSTEM only) and checks and runs that copy; stops the services and `pg_dump -Fc`
  to `data/updates/backup/<from>-<id>.dump` (a new version can migrate the
  schema, so code alone is not enough to go back); runs Setup with
  `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-` (so every message box
  `F7FIVE0.iss` can show after the wizard, `CurStepChanged` and anything it
  calls, is `SuppressibleMsgBox` with a default button, never `MsgBox`, which
  ignores the switch and hung the 1.0.17 update until the 45-minute deadline; a
  failed `install.ps1` makes Setup exit 10 through `GetCustomSetupExitCode`); waits up to 5 minutes for
  `/api/health` to report the new version and `/stream/health` and the web port
  to answer 200; on any failure `pg_restore --clean`, runs the cached previous
  Setup (`data/updates/setup`, copied there by Setup itself via `{srcexe}`, kept
  to the current and previous version; the `.iss` skips that copy when Setup runs
  from the cache, which is how a rollback runs), and health-checks the old
  version. It refuses to start without that cached Setup. `status.json` carries
  the phases `verifying`, `backup`, `installing`, `health_check`, then `done`,
  `rolled_back` or `failed` (plus `queued`, `downloading`, `rolling_back`); the
  page polls it across the restart. A silent upgrade keeps settings: the wizard
  sends answers only on a new install, `.env` keys that exist always win
  (`Merge-EnvFile`), and an upgrade keeps the Windows account the services
  already run as. Phones: every Setup bundles the matching APK, so updating the
  server is updating the app; `GET /api/client/android-app` then reports the new
  version and the app's own "Update from your server" offer follows.
- Passkeys (WebAuthn) are on only when an RP id resolves (WEBAUTHN_RP_ID or
  the host of an https PUBLIC_URL); clients read `/api/client/features`.
  Allowed Android apps and certs come from WEBAUTHN_ANDROID_CERT_SHA256 /
  WEBAUTHN_EXTRA_ANDROID_APPS (blank = the official cert,
  `OFFICIAL_ANDROID_CERT_SHA256` in `config.py`). `/.well-known/assetlinks.json`
  is generated by the API and proxied by `proxy.ts`; never ship a static one.
- Official APKs are signed locally with `scripts\release-apk.ps1`. No signing
  keys or secrets in CI. Phone builds are 64-bit (`arm64-v8a`); a 32-bit
  `-armv7` build is optional. The script uploads to a draft release; pushing
  the tag makes CI bundle the APK into Setup.exe (no APK, no release), and
  `install.ps1` copies it into `data/downloads`, so the server and the app it
  hands out are always the same version.
  The README downloads badge counts the Setup file only (shields.io has no
  wildcard, the asset name is matched exactly), so each release bumps the version
  in its URL (`latest/F7FIVE0-Setup-<version>.exe`) in the same `chore/app-<version>`
  branch. CI still downloads the APK and its `.sha256` from the draft; GitHub
  documents no way to fetch an asset without counting it, and the badge no longer
  reads those counts.
- Android native dependencies must not float. `react-native-google-cast` asks for
  `play-services-cast-framework` with the version `+` unless the root project sets
  `ext.castFrameworkVersion`; on 2026-10-20 `+` moved from 22.3.1 to 23.0.0, which
  pulls `androidx.mediarouter` 1.9.0-beta01 (needs compileSdk 37 and Android Gradle
  plugin 9.1) and failed `checkReleaseAarMetadata`. `plugins/withGoogleCast.js` pins
  22.3.1 in the root build.gradle that `expo prebuild --clean` regenerates (test:
  `src/cast/__tests__/castFrameworkPin.test.ts`). Move the pin only with the Expo SDK
  upgrade. A release build that fails at `checkReleaseAarMetadata` after a quiet week
  means a floating version moved: look in `~/.gradle/caches/modules-2/files-2.1`.
- Android downloads are stamped, never re-signed: the API adds the server's
  addresses (PUBLIC_URL, the address used, HOME_URL or LAN IP) as one pair in
  the APK Signing Block (`services/apk_stamp.py`, `services/android_app.py`,
  `/api/client/android-app*`); the app reads it back with
  `mobile/modules/f7five0-stamp`. Pair id 0x46374635 is fixed: installed apps
  look for it. `/download/android` (web) only redirects to a signed link.
- Server addresses in the app (`mobile/src/lib/serverUrl.ts`, pure and unit tested):
  a bare address defaults to `http` only for localhost and loopback, RFC 1918,
  link-local 169.254/16, CGNAT 100.64/10 (Tailscale), `.local` and single-label
  names (`isPrivateHost`); everything else, a public IPv4 address included,
  defaults to `https`. An explicit `http://` to a public host asks for confirmation
  on the sign-in screen before the address is saved or a password is sent
  (`isPublicCleartext`, `cleartextWarning`). Stamped addresses keep the scheme they
  carry. That http only works because the manifest allows cleartext:
  `mobile/plugins/withCleartext.js` sets `android:usesCleartextTraffic="true"` on
  every prebuild (listed in `app.config.ts`, test `src/lib/__tests__/cleartext.test.ts`).
  Android blocks http for apps targeting API 28+ without it, and through 1.0.19
  the app could not sign in to a LAN server ("Can't reach that server"). The JS
  rules above decide when http is fine; never remove the plugin.
- Video taps on Android: since react-native-video 6.16 the Android view (media3
  `PlayerView`) swallows touches, so a `Pressable` wrapped around `<Video>` never
  gets `onPress` (upstream issue 4750, still open on 6.19.3). The phone player
  (`mobile/src/video/VideoPlayer.tsx`) keeps a plain `View` (`collapsable={false}`,
  absolute fill) right after the `<Video>` so a tap lands on an RN view and bubbles
  to the Pressable that toggles the controls. Without it the controls hid after
  5 s and never came back (1.0.18, every video). Keep that view, and never rely
  on a native view passing a tap up to a JS touchable.
- Saved library views (which Music browse tab, movie genre and sort, TV
  filter, Music Videos order, Mixes picker values; on the app the hub chips,
  sort/filter and genre) live on the server, per user, in `user_view_prefs`:
  `GET /api/view-prefs` and `PUT /api/view-prefs/{key}` (web through the
  library BFF at `/api/library/view-prefs`). Web pages use `useViewPref` from
  `frontend/lib/use-view-pref.ts` (keys, defaults and allowed values in
  `lib/view-prefs.ts`); the app uses `useViewPref` from
  `mobile/src/state/viewPrefs.ts`. Don't keep view state only in
  localStorage or AsyncStorage; the app's AsyncStorage copy is a cache.
- Title sort matches the server everywhere. The server orders by
  `_sort_expr` (the sort override, else the title, lowercased, one leading
  "the ", "a " or "an " dropped). The phone sorts its lists on the device, so
  every Title or Name sort option uses `ui/sortFilter.ts::titleSortKey`, and the
  movie and series lists carry `sort_title` for it. Before this, the phone filed
  every "The ..." title under T.
- Poster wall on return (web): the Movies page used to throw its list away on
  unmount, so every return showed placeholders until `/api/library/movies` came
  back (about half the time to the first 20 posters), then rendered the tiles;
  the art itself was already served from the browser cache with no request.
  `frontend/lib/list-cache.ts` keeps the last list in a JS Map for the life of
  the tab (no service worker, IndexedDB or CDN): a copy under 30 s old is
  used with no request, an older one paints first and is then refetched. A
  movie edit (`movies/[id]` `onApplied`) calls `invalidateLists("movies")`; a
  new list page that adopts the cache must do the same for its edits. The
  first 24 posters load eager and the wall's links do not prefetch. Art rules
  above are unchanged.
- Admin-only account creation. No self-serve sign-up.
- Phone now playing comes from the active track's own fields, never from
  `activeIndexRef` / `queueMeta` (`mobile/src/player/PlayerProvider.tsx`). Every
  Track given to react-native-track-player carries `mediaFileId`, `trackId`,
  `albumId`, `artistId`, `artPath`, `kind`, `episodeId`, `podcastId` and
  `durationSec` (`songEntry`, `playEpisode`), and the pure
  `nowPlayingFromTrack(activeTrack)` builds the value the mini player, Now
  Playing, "Play album next" and the album screen's red row read. The old code
  took the title from `useActiveTrack()` but the album and art from
  `queueMeta[activeIndexRef]`, which the async track-changed listener updated
  later, so everything but the title was one track behind. `activeIndexRef` is
  set from the `PlaybackActiveTrackChanged` event's `index` as the first
  statement of the listener, before any await, and the play report for the track
  left uses the event's `lastTrack` / `lastPosition`. Queue edits that need a
  slot (`playNext`) ask `TrackPlayer.getActiveTrackIndex()` when they run.
  `queueMeta` stays only for the Queue panel and the server queue sync, kept
  parallel to the native queue on every edit. Play starts the tapped track first
  (`queueLoad.ts::loadQueueInStages`: sign one, reset, add, play, then sign and
  add the rest around it) under a `playToken.ts` token, so the latest tap wins and
  a second tap on the same list while it starts is ignored; `starting` in the
  player context drives the busy Play and Shuffle buttons. `togglePlay` asks
  `getPlaybackState()`, not a React ref. Detail screens use the shared
  `mobile/src/ui/BackButton.tsx`.
- Passwords are argon2id (PR #21, `services/security.py`). Never write a bcrypt hash
  again. `_legacy_prehash` stays only to verify older
  bcrypt(SHA-256) hashes until each account signs in, and a good sign-in
  rewrites the hash as argon2id. `verify_login_password` keeps running both
  checks while both kinds exist, so response time doesn't reveal which usernames
  exist. A test that needs an old hash uses a fixed hash string made by the old
  code: rebuilding one with `hashlib.sha256` raises a CodeQL
  `py/weak-sensitive-data-hashing` alert.
- Car, headset and lock-screen resume (mobile, 1.0.24). The phone keeps its
  last session in `mobile/src/player/lastSession.ts` (podcast episode and place,
  or the music queue with its track and position). A remote Play with nothing
  loaded rebuilds it through `sessionResume.ts` (used by `service.ts` and
  `AndroidAutoBridge.tsx`). On open, the app first takes over a queue the native
  player still holds, and only then restores the last session paused, so the
  mini player and the audio agree. RemoteSeek ignores ExoPlayer's unset time
  (Play on an ended track used to seek to it and restart a podcast from 0). The
  podcast saver holds back an unexplained backward read for 60 s, saves on
  Stopped (never a 0), and re-sends the phone's copy with its time at resume, so
  the server keeps the newer place. Car Stop pauses; never call `stop()` there.
  Android won't restart a fully killed app from a media key, so that case needs
  one app open.
- Release notes (1.0.24). Every release needs `release-notes/<version>.md`:
  plain-language bullets for the people running F7FIVE0, no hashes, PR numbers
  or code terms (`release-notes/README.md`). `scripts/release-body.ps1` (called
  by `release.yml`) builds the GitHub release body: that file, then the line
  `<!-- f7five0:download-guide -->`, then the "Which file do I need?" guide and
  GitHub's generated notes. A missing notes file still publishes, with a
  fallback line. Admin > Updates shows only the part above the marker, for
  every version the install would get, newest first; older releases with no
  marker lose the guide and the Full Changelog line. The marker must equal
  `RELEASE_NOTES_MARKER` in `frontend/lib/release-notes.ts`: change both or
  neither. `whatsNew` drops HTML comments line by line, never by string
  replacement (CodeQL `js/incomplete-multi-character-sanitization`).
- Season art (1.0.24). Season posters are `art_overrides` rows with entity
  `season` (entity id = `seasons.id`, role `poster`), served at
  `/api/art/season/<id>/poster`; `seasons.poster_path` is unused. Sources,
  strongest first: admin pick, folder sidecar (`seasonNN-poster.*`,
  `seasonN-poster.*`, `season-specials-poster.*` in the show folder, or
  `poster|folder|cover.*` in the season folder), Sonarr season images, then TMDB
  (only for seasons with no art). The web falls back to the show poster. Series
  detail carries `seasons[]` (number, poster, visible episode count). The Home
  hero album bio is up to 4 whole sentences within 480 characters
  (`services/bio_excerpt.py`), beside the title, with no CSS line clamp.
- Never let an *arr URL or key reach a log or an error message. An *arr image
  URL carries `apikey=` in its query. CodeQL `py/clear-text-logging-sensitive-data`
  follows *arr settings into the URL, a URL rebuilt without the key, and any
  exception message that quotes it. Log entity, source and status only, and keep
  query strings out of `ArtValidationError` messages.
- Watch Together rooms (backend, `api/rooms.py`, `services/rooms.py`,
  `services/room_clock.py`; spec `f7-watch-together_task_v2.md`). Off until an
  admin turns it on (`room_settings`). Rules that are easy to break:
  - The live channel is `GET /api/live?client_id=<uuid>` and `GET /api/time`
    only. `POST /api/live/command` is gone (it let any signed-in user publish any
    event type to everyone); never add a generic client-to-server publish route.
    Client messages get typed, room-scoped routes.
  - `live_hub.publish()` is for system-wide events and refuses `room.*` types.
    Room events go through `publish_to(user_ids, ...)` with the member set read
    from the database at publish time (`rooms.Outbox`, flushed after commit).
  - `GET /api/live` depends on no database session: `authenticate_stream` opens
    its own short `db_session` through `resolve_session_user` (the same helper
    `current_user` uses) and copies out plain values, so an open stream holds no
    pooled connection. The stream re-checks its session FAMILY every 20 s on a
    monotonic clock (a rotation is not a revoke; an explicit revoke anywhere in
    the family ends it) and closes at the token `exp` with `hub.bye`.
  - `BodyCapMiddleware` caps `/api/rooms` bodies at 4 KB by counting the bytes
    read, not by trusting `Content-Length`.
  - Room commands take the in-process per-room lock AND `SELECT ... FOR UPDATE`
    (`USE_INPROCESS_LOCK`, `USE_ROW_LOCK` are test seams only); `rev` is gapless.
  - Sync numbers live in `docs/room-sync-vectors.json`, read by the backend
    tests and, later, the web and phone clients. A catch-up (joiner, recovering
    member, drift hard seek) never creates a hold. A member's hold budget counts
    the 1.2 s restart delay.
  - Q1 (which media kinds a room may play) is `room_policy.ROOM_MEDIA_KINDS`;
    Q3 (what happens when the host leaves) is `room_policy.on_host_leaves`. Each
    has its own test, so changing either is a few lines.
  - The Requests notification endpoints only know `models.notification.REQUEST_KINDS`.
- Writing style for docs, comments, and commits: plain and direct, no em
  dashes.

## Admin

- `/admin` is an overview dashboard (needs attention, status tiles, streams,
  sessions, recent plays and sign-ins, a settings grid). Each settings area is
  its own page: `/admin/users`, `library-folders`, `scans`, `metadata`, `arr`,
  `audio-analysis`, `remote-access`, `updates` and `activity` (sessions, auth
  events, play history).
- `app/admin/layout.tsx` checks the admin role once (members get "This area is
  limited to administrators") and wraps every admin page in `AuthShell`;
  subpages also get the section list (defined in that file,
  `aria-current` on the current area). Pages read the signed-in admin with
  `useAdminMe()`.
- The pure rules live in `frontend/lib/admin-dashboard.ts` (no React, no `@/`
  imports, covered by `admin-dashboard.test.ts`): the area list
  (`ADMIN_AREAS`), the old-anchor map (`ADMIN_HASH_MAP`,
  `adminRedirectForHash`, `resolveAdminHref`), the needs-attention rules
  (`buildAttentionItems`), the meter threshold (90 percent warns) and the tile
  summaries. The overview's data and its one shared poll (10 s, 60 s for the
  count tiles, paused while the tab is hidden) are in
  `components/admin/useAdminOverview.ts`; every source fails on its own.
- A new admin area needs a subpage under `app/admin/<area>`, an
  `ADMIN_AREAS` entry (the section list and its tile status in
  `settingsTiles`), a row in `components/admin/SettingsGrid.tsx`, and a hash
  entry in `ADMIN_HASH_MAP` so an old `/admin#<section>` link still lands. The
  backend's reminders still send `/admin#metadata` and
  `/admin#library-folders`; the overview redirects them, so the backend was not
  touched.
- Admin UI uses the v3 tokens only: no raw hex, no `neutral`/`gray`/`zinc`
  classes, `bg-hive` once on the overview (the Update button), red text is
  `text-hive-text`, every status pairs an icon with a word, times and counts
  use `tabular-nums`, touch targets are 44 px. A QR code stays black on white
  (`lib/qr-colors.ts`). The admin no longer folds sections; the
  `admin.collapsed` view pref stays valid so an old stored value still parses.
- Every count or "needs attention" in Admin opens the list behind it. Needs
  attention items link to the exact view (`buildAttentionItems`: a scan item to
  `scanRowHref(id)` with the first failed file as its detail, library health
  items to `healthViewHref(view)`), and the item text is a link too. Library
  health's tiles are tabs over `?view=missing|eligible|errors|unreachable`
  (`lib/library-health-view.ts`), backed by
  `GET /api/admin/library/health/files?state=missing|error` (paged) and
  `GET /api/admin/library/health/unreachable-folders`. Pages read `?show=` /
  `?view=` from `window.location` after mount, so they need no Suspense
  boundary for `useSearchParams`.
- The Account page (`app/account/page.tsx`) follows the Admin look:
  `AdminPageHeader`, one bordered panel per section, a section list on the left,
  the `app/admin/admin-ui.ts` input and button classes with `min-h-tap`, v3
  tokens only.
- `GET /api/libraries` (and `/api/library/libraries`) answers a bare array. Read
  it with `loadLibraries` (`lib/libraries.ts`); the Organizer once read
  `{libraries: [...]}` and always showed none.

## Design system

`design/` is an export of the F7FIVE0 Design System artifact in Claude, not
hand-maintained source. The web and app read from copies of it:

- `frontend/app/f7five0-tokens.css` is a byte-identical copy of
  `design/f7five0_tokens_v3.css`, imported by `app/globals.css`.
- `frontend/tailwind.preset.ts` is a byte-identical copy of
  `design/f7five0_tailwind-preset_v3.ts`, used by `tailwind.config.ts`.
- `mobile/src/state/f7five0-theme.ts` is a byte-identical copy of
  `design/f7five0_rn-theme_v3.ts`; `mobile/src/state/theme.ts` builds on it.

Keep those three copies byte-identical to `design/`. To change tokens, edit the
artifact, re-export into `design/`, and re-copy. Fonts are Archivo (400 to 900);
icons are Lucide (stroke 2.25, square caps, miter joins) behind the shared
`Icon` components. Marks come from `design/logos/`; the web and mobile asset
scripts render from there. Dark only this pass; the light token block is unused.

## Checks before calling something done

```powershell
cd backend; python -m pytest -q
cd frontend; npm run build; npm run lint
cd mobile; npm run typecheck; npm test
```

Installer changes: parse-check with
`[System.Management.Automation.Language.Parser]::ParseFile(...)`, run
`installer\tests\download-verify.ps1` and `installer\tests\update-verify.ps1`
under Windows PowerShell 5.1 (`powershell.exe`, not `pwsh`), and do a real run
on a clean Windows VM before tagging a release. Self-update (Admin > Updates)
is only proven by a real update on a VM: the tests use a stub Setup.

## Session log

- 2026-10-21 (Cowork, 1.0.18 review fixes, branch `fix/review-1.0.18` from `main`
  `16e8a73`, spec `projects\f7five0\handoffs\f7five0-review-1.0.18_task_v2.md`):
  Jon's 1.0.18 review on the FuegoTest VM (punch list
  `tasks\ui-review-1.0.18_punch-list_v1.md`). Commits, in order: Organizer lists
  libraries (it read `{libraries}` from a bare array); scan error list
  (`error_items`) and the `uq_tracks_album_disc_track` fix (the slot test fails on
  main with the same IntegrityError the VM showed); Scans rows Show errors and a
  missing-files link; Library health drill-down (tiles open lists, two new admin
  endpoints); Needs attention deep links with the first failed file; Account in
  the Admin style; Python from the pinned python.org installer instead of winget,
  plus `Format-WingetLine`. Item 5 (Path mappings said "No mappings yet") was a
  cached page, nothing changed. Checks in the cloud sandbox (Linux, Python 3.13):
  pytest 1428 passed (15 skipped), web build ok, lint 0 errors, web tests 382, installer
  parse check clean and `winget-line.ps1` 10 of 10 under pwsh 7; mobile untouched,
  not run. Not checked: `download-verify.ps1` under Windows PowerShell 5.1 (its 3
  `file://` checks fail under pwsh 7 on Linux, the same on main), the Python
  installer's real hash and signature (the Sha256 is the winget-pkgs manifest
  value for 3.12.10; python.org was not reachable from the sandbox, so confirm
  with `Get-FileHash` and `Get-AuthenticodeSignature` on Jon's PC), and a clean-VM
  install from the "no prereqs" checkpoint.
- 2026-10-26 (Cowork, movies not playing and phone "The" sort, branches
  `fix/nvenc-driver-floor` and `fix/mobile-article-sort` from `main` `16e8a73`):
  on Jon's PC every movie with AC3 audio did nothing on Play (web and phone);
  episodes with AAC direct-played, so only movies looked broken. The variant
  playlist answered 500 `transcode_failed_rc_4294967256` (-40); the Stream log
  said "Driver does not support the required nvenc API version. Required: 13.1
  Found: 13.0 ... minimum required Nvidia driver for nvenc is 610.00". GTX 1060,
  driver 582.28, the pinned ffmpeg 9.0.2. Jon set `NVENC_ENABLED=false` and
  restarted F7FIVE0-Stream; movies play (checked in the browser pane). Fixes:
  the runtime NVENC check and the Setup test encode (see the NVENC rule), and
  the phone's Title sort now drops a leading the/a/an and uses `sort_title`
  (movie and series lists now carry it). Checks in the cloud sandbox (Linux,
  Python 3.13): pytest 1428 passed (15 skipped; one run hit the known organizer
  flake), mobile typecheck clean, jest 479. On Jon's PC: installer parse check
  clean, `download-verify.ps1` and `update-verify.ps1` pass under Windows
  PowerShell 5.1. The probe on the GTX 1060: 9.0.2 and 8.1.2 exit -40
  ("Required: 13.1 Found: 13.0"); 8.1.1, 8.1, 8.0.1, 8.0 and Jon's PATH 8.1 full
  build exit 0. FFmpeg is re-pinned to 8.1.1 (GyanD GitHub release URL, hash
  from the downloaded file). Not done: a Setup run on the PC or a VM to see the
  ffmpeg replace and the NVENC test in the install log. The unmerged
  `fix/review-1.0.18` branch is separate.

- 2026-10-20 (Code, 1.0.18 migration fix, branch `fix/migration-pg-uuid`): the
  FuegoTest VM update from 1.0.9 to 1.0.17 stopped at `alembic upgrade`: 0030's
  data step bound ids as `::VARCHAR` into `library_folders.id` (uuid) and
  PostgreSQL refused it. 0031 had the same pattern (`watch_history.ref_id`, every
  id WHERE) plus `media_files.kind` / `scan_state` enum vs varchar compares. Both
  now use `_UUID` and cast the enums (see the data steps rule). 0032 and 0033
  were read: schema only, no data step, unchanged. New opt-in
  `tests/test_migration_pg_upgrade.py` upgrades 0029 to head on PostgreSQL with
  real rows (two movie folders plus a TV folder, a watched movie and episode, a
  played track, a missing file); it failed on main's 0030 with `DatatypeMismatch`
  and, with only 0030 fixed, on 0031's `ref_id`; it passes now. The Setup "setup
  did not finish" box is `SuppressibleMsgBox`, and a failed `install.ps1` now
  makes Setup exit 10 (`GetCustomSetupExitCode`; before, Setup exited 0 and
  update.ps1 waited for the health check). ISCC compiles it (stub payload);
  not run: its `PrepareToInstall` stops the live services. Version 1.0.18
  (versionCode 19). Checks on the branch: pytest 1424 passed (11 skipped), web
  build ok, lint 0 errors, mobile tsc clean, jest 476. Logs in the vault
  `projects\f7five0\smoke\migration-pg-fix\`. Released as v1.0.18 from `main`
  `f093367` (merge `--no-ff`, APK from `release-apk.ps1`, tag pushed). CI on that
  commit failed only on the flaky organizer undo test (`undoing` vs `undone`,
  same failure on `f1684b5` before this change). Real-data rehearsal: a read-only
  `pg_dump -Fc` of the live `f7five0` database, restored into `f7five0_migtest`
  on the dev cluster (55432), went 0029 to 0033 head in 6 s, no traceback, then
  the scratch database was dropped (`rehearsal.txt`). The dump stays in
  `C:\f7dev\migtest`. The live install's `.env` is Administrators only, so the
  dump is a command Jon runs elevated with the `DATABASE_URL` account. Not done:
  Jon's 1.0.9 to 1.0.18 update on the VM.

- 2026-10-20 (Code, v1.0.17 release of the Library Management merge): v1.0.17
  (versionCode 18) is released from `main` `92bbf2f` (Setup, APK, zip, SBOMs and
  `SHA256SUMS.txt`; CI, CodeQL, the test Setup and the tag's Release run green). It
  ships `4143a29` Merge Library Management (phases 1 to 4: named libraries and
  per-user access, metadata locks and library health, bulk actions and video versions
  and collections, the organizer) with four migrations, 0030 to 0033. Those ran on
  SQLite in tests only; no PostgreSQL run and no clean-VM install or upgrade from
  1.0.16 (Jon waived the VM). The first APK build failed on a floating Cast SDK
  version; `fix/pin-cast-framework` pins it (see the native dependencies rule).
  Checks on `main` `a1ec102`: pytest 1424 passed (10 skipped), web build ok, lint 0
  errors, web tests 370, mobile typecheck clean, jest 473, mobile lint 0 errors. CI
  failed once on `a1ec102` in `test_organizer_roundtrip.py` (expected `undone`, got
  `undoing`) and passed on the next commit and five local runs: a flaky timing
  assumption in the organizer undo test, not chased. Logs in the vault
  `projects\f7five0\smoke\release-1.0.17\`. The Library Management work has no
  CLAUDE.md rules yet; add them. Still open from 1.0.16: Jon's Chromecast device check.
- 2026-10-17 (Code, v1.0.16 wrap-up and Chromecast fix): v1.0.16 (versionCode 17) is
  released from `main` `a1bf13a` (Setup, APK, zip, SBOMs and `SHA256SUMS.txt`; CI,
  CodeQL and the Release run green; test Setup from the draft built first). Merged
  `--no-ff`, in order: `fix/phone-playback-sync`; `fix/continue-label-tv-pwa` (the TV
  rail and PWA shortcut say "Continue"); `fix/continue-mv-release-art` (the Continue
  rail sent a music video release's `cover_path`, a path on the media drive no client
  can load, so those tiles were blank; it now sends the watched video's thumb or
  nothing); `chore/download-count` (README badge reads the Setup file only; `release.yml`
  left alone because GitHub documents no way to fetch a draft asset without counting
  it); `fix/cast-stream-identity`; `fix/cast-sender-handoff`; `chore/app-1.0.16`.
  The Chromecast fix: the Stream log showed about 30 `same viewer switched to variant`
  kills in a minute. With NVENC the receiver's player hopped the master playlist's three
  rungs and each hop killed the encode something else was reading, and the phone's cast
  start shared the phone's own encode identity. A cast start now carries a `c` token part
  and one rung (see the cast stream identity rule); tests in
  `backend/tests/services/test_cast_stream_identity.py`. The phone unmounts its `Video`
  while casting and resumes at the receiver's place; the web mints a cast stream and stops
  hls.js loading. The phone's own ExoPlayer playback did hop rungs on an NVENC server, so
  it is now pinned to one rung (`video/rungPin.ts`). Which card "Birmingham (Board Mix)" is
  could not be confirmed (the install's `.env` and database are not readable from a dev
  session); if it is an album, a blank tile is missing art data. Checks on `main`
  `c02eee6`: pytest 1186 passed (10 skipped), web build ok, lint 0 errors, web tests 364,
  mobile typecheck clean, jest 469. Logs in the vault `projects\f7five0\smoke\wrap-up-1.0.16\`
  (`*-v2.txt`). Not done: a clean-VM install (not run for this release) and Jon's
  Chromecast device check (cast a transcoded movie from the phone and the web past a
  minute, disconnect and confirm the resume, then no `same viewer switched` in the Stream
  log between the cast job and the play job). `release-apk.ps1` run from pwsh 7 spawns
  Windows PowerShell with PowerShell 7's module path and dies at `Get-FileHash`; reset
  `PSModulePath` to the machine value first.
- 2026-10-17 (Code, phone playback fixes, branch `fix/phone-playback-sync`, merged
  in the v1.0.16 wrap-up and hand tested on a phone by Jon, it passes): six problems on the phone app 1.0.15, four of them one bug. Now playing
  mixed the active track's title with the previous track's album, art and ids, so
  "Play album next" queued the wrong album and the album screen's red row sat one
  track behind. Fixed by putting the meta on each Track and building now playing
  from the active track alone (see the rule above). Play now signs only the tapped
  track before it starts, the latest tap wins, and Play / Shuffle show a spinner
  while starting; `togglePlay` reads the native state. A shared `BackButton` is on
  the music artist, album, movie, show, season, music-video artist and release and
  podcast show screens. New tests: `nowPlayingFromTrack`, `queueLoad`, `playToken`.
  Mobile typecheck clean, jest 449 passed (426 on main), lint 0 errors. A signed
  1.0.15 APK (versionCode 16, no upload, no tag) was built from the branch for a
  sideload over the installed one. Not hand tested on a phone: Jon's checks are
  skipping through the She Wants Revenge album watching art and the red row,
  "Play album next" from the mini player menu, several fast Play taps, and Back
  from an artist. Evidence is in the vault `projects\f7five0\smoke\phone-playback-fixes\`.
- 2026-10-17 (Code, admin dashboard run): `/admin` is now an overview dashboard
  and every settings area has its own page (see the Admin block:
  `app/admin/layout.tsx`, `lib/admin-dashboard.ts`, and the subpage + tile + hash
  rule). Merged `--no-ff` to `main`, in order: `feat/admin-dashboard`;
  `fix/arr-sync-progress` (the *arr sync saves 25 items at a time and reports
  done of total, the separate "*arr sync" Scans row is gone);
  `fix/path-mappings` (Admin > Library folders > Path mappings, no restart, stored
  paths rewritten in place so watch history stays, unreachable *arr folders
  flagged, the Scans row names a drive the service cannot see);
  `fix/setup-path-mappings` (Setup writes `PATH_REWRITE_RULES` for *arr drive
  letters); `fix/continue-rail-label` (Home rail is "Continue"). A phone-header
  CSS fix rode along with the dashboard because the 390 px screenshot was 499 px
  wide before it. Checks on main `467284c`: pytest 1166 passed, web build and
  lint ok (0 errors), web tests 354, mobile typecheck and jest 426, installer
  Pester 74, download-verify and update-verify ok. Logs, screenshots and the
  four repro notes are in the vault `projects\f7five0\smoke\admin-dashboard\`.
  Nothing hand tested on a real install: Jon's checks are Sync now with counts
  during the run, adding the `N:` mapping in Admin with the `.env` line removed,
  Setup on a VM with a mapped drive and a Radarr key in `.env`, and Home on web
  and phone. Follow-ups: the TV rail and the PWA shortcut still say "Continue
  Watching"; the "Birmingham (Board Mix)" card has no art; the dock-over-page
  screenshot is unconfirmed.
- 2026-10-29 (Hermes, 1.0.18 hand-test fixes): the squash.fuegofam.com hand
  test of 1.0.18 on the FuegoTest VM found these; each fix is its own branch and
  PR (#3 to #13), merged `--no-ff` to `main` in this order:
  `fix/organizer-libraries` (L-10, Organizer read `r.libraries` from a bare
  list; overlaps PR #2), `fix/library-health-counts` (L-05, Unmatched and
  Missing art cards; overlaps PR #2), `fix/rerun-after-failed-install` (I-11,
  "upgrade" now means `.env` plus `data\install-complete.json` or a registered
  F7FIVE0-API service; the rerun reuses the DB password in `.env`),
  `fix/finish-page-warnings` (I-03, the finish page summary is a scrolling memo),
  `fix/album-artist-radio` (W-10), `fix/art-modal-refresh` (A-07/A-12/A-05, the
  art dialog goes through client-api; File info path case; no error code
  prefix), `fix/watch-title-queue` (watch title never shows an unrelated queue
  item), `fix/movie-versions-merge` (L-08, same-library copies are versions:
  scan reuses the movie and `merge_twins` runs after each folder scan),
  `fix/back-keeps-place` (W-06), `fix/install-native-stderr` (venv Python runs
  through `Invoke-VenvPy` so a redirected install.ps1 doesn't stop on alembic's
  INFO stderr), `fix/node-acl-service-user` (I-14, `runtime\node` is
  `icacls /reset` after the Move-Item from %TEMP%, or a -ServiceUser account
  can't start F7FIVE0-Web). Checks on the merged tree: pytest 1435 passed, web
  tests 405 + tsc + build, lint 0 errors, installer Pester 93, ISCC compiles.
  A Setup built from it (1.0.19-hermes) passed I-14 on the VM (fresh
  `-ServiceUser` install, all three services run as the account before and after
  a silent Setup over it). CI on the PRs is red only for new advisories
  (Next.js GHSA-2464-fhr4-w9xw critical RCE and two more, undici in mobile,
  Pillow/certifi/dnspython in the lock) and the flaky
  `test_organizer_roundtrip` undo state on Linux; those need their own fix
  before a release. Still open from the hand test (feature calls for Jon): web
  movie download (W-05), bulk Select (L-07), favicon at 16 px (W-20), artist
  mixes want a pasted id (W-12), albums under "Other" (W-16), art "Remove
  override" loses the previous picture (A-07). Not hand retested yet: I-03,
  I-11, L-05, L-08, L-10 to L-15, W-06, W-10.
- 2026-10-29 (Hermes, security advisories): merged `fix/security-advisories`
  (PR #14) after CI went red on new advisories: next and eslint-config-next
  16.4.3 (two critical unauthenticated RCEs and a DoS in <=16.4.0), undici
  6.29.1 in the phone lock, Pillow 13.0.0 (no 12.x fix), certifi 2026.10.23,
  dnspython 2.9.1. decode-uri-component GHSA-qr28-fpjm-wq7f is a reviewed
  runtime exception in `mobile/npm-audit-exceptions.json` (the only fix is
  ESM-only and query-string 7 under expo-router 6 requires it); it retires with
  the Expo SDK upgrade. Side fix: `api/art.py` registers image/webp, because
  Python 3.12's mimetypes has no .webp entry and the sized art copies went out
  as application/octet-stream on Setup installs. CI green on the PR (all jobs);
  locally pytest 1433 on Python 3.12.10 with the new lock, web 405 + build,
  mobile jest 476 + verify. Not yet checked on a real install: art and posters
  render (Pillow 13 thumbnails), web pages under Next 16.4.3.
- 2026-11-01 (Hermes, v1.0.19 and v1.0.20): Jon reported no on-screen controls on
  music videos on Android; the cause was the react-native-video tap bug (every
  video; see the video taps rule). v1.0.19 (versionCode 20) released from `main`
  `9bc793d` with everything since 1.0.18: the hand-test and security merges
  already on `main`, then merged `--no-ff`: `fix/nvenc-driver-floor`,
  `fix/mobile-article-sort`, `fix/review-1.0.18` (PR #2, reworked: `main` merged
  in; Organizer and `lib/libraries.ts` take main's loader, Library health keeps
  PR #2's tiles plus main's Unmatched and Missing art counts as info tiles and
  main's empty-list text; its red CI was only the pip-audit gate),
  `fix/video-controls-tap`, `chore/app-1.0.19`, and `fix/advisories-nov` (CI went
  red on new advisories after the merge: pyasn1 0.6.5 in the lock, an npm
  override pins node-forge 1.4.2 (proven with `npx expo export --platform
  android`), two stale exceptions removed). The PR #2 Python pin was checked
  here: the python.org 3.12.10 file matches the manifest hash and is Valid,
  signed by Python Software Foundation. Checks on the merged tree: pytest 1450
  passed (11 skipped), web tsc + 414 tests + build, lint 0 errors, mobile tsc +
  jest 479 + lint 0 errors, installer parse clean, download-verify,
  update-verify, winget-line and duckdns-migrate pass, Pester 93 of 93 (Pester
  3.4 under Windows PowerShell 5.1; the tests fail in setup under Pester 5). The
  dev database (C:\f7dev, 55432) went 0029 to 0033 on PostgreSQL with no error.
  The arm64-only release APK cannot start on the x86_64 emulator (1.0.18 fails
  the same way), so an x86_64 copy of the same code was tested: controls show at
  start, hide after 5 s, a tap brings them back, Pause and Back 10 work. That
  test also found the app could not reach a plain-http server at all. v1.0.20
  (versionCode 21) from `main` `8e69a97`: `fix/android-cleartext` (see the server
  addresses rule) and `chore/app-1.0.20`. On the emulator with no hand edits,
  sign-in to `http://10.0.2.2:3101`, art and a music video all work over http;
  `aapt2 dump xmltree` shows the flag in the signed APK. jest 482, CI and CodeQL
  green on both release commits, both Release runs published Setup, APK, zip,
  SBOMs and `SHA256SUMS.txt`. Not done: a real phone check (controls tap, LAN
  sign-in), a clean-VM Setup, and Jon's update of the live server from 1.0.18.
- 2026-11-20 (Hermes, silent Setup fixes, PR #22 and PR #23): a fresh silent
  install (`/VERYSILENT /SUPPRESSMSGBOXES`, the winget case) hung forever on the
  FuegoTest VM. Inno runs `NextButtonClick` for every page even when silent, the
  blank admin password failed the admin page check, and its plain `MsgBox`
  ignores `/SUPPRESSMSGBOXES`. PR #22 (merged, `31f3ea5`) returns early from
  `NextButtonClick` when `WizardSilent`; install.ps1 already handles a missing
  admin (the first local browser visit makes it). PR #23 makes a silent Setup on
  a PC that already has PostgreSQL say how to give the `postgres` password (rerun
  without the silent switch, or the last line of `data\postgres-superuser.txt`)
  and documents it in INSTALL.md. VM runs from the "No F7FIVE0" snapshot: a fresh
  silent install exits 0 in 20 min, headless Edge in the VM creates the admin
  (argon2id hash, a second create 409), a create from the host through NAT
  answers 403 `setup_local_only`; with F7FIVE0 uninstalled and PostgreSQL kept, a
  silent Setup exits 10 in 6 min with the new message, and after writing the
  password file a silent Setup exits 0 and makes the database. Checks: installer
  parse clean, `update-verify.ps1` (new checks for both) and `download-verify.ps1`
  pass under Windows PowerShell 5.1, CI green on both PRs. Two Hermes sessions
  running `build-dist.ps1` in the same checkout collide in `npm ci`
  (EPERM/ENOTEMPTY in `frontend\node_modules`); run one build at a time.
- 2026-11-20 (Hermes, v1.0.22): released from `main` `835371a`. Merged `--no-ff`
  since 1.0.21: PR #16 signing prep (PRIVACY.md, the opt-out update check
  `UPDATE_CHECK_ENABLED`, self-hosted Archivo with `font-src 'self'`), PR #17
  first-run admin (loopback-only `POST /api/setup/admin`, so a silent install
  needs no password), `fix/next-16.4.6` (Next's own build gate stopped on two
  moderate advisories), PR #19 first-run review fixes, PR #21 argon2id passwords,
  PR #22 and PR #23 (entry above), PR #20 signing policy (the release notes say
  "signed" only after the sign step checks a Valid signature), and
  `chore/app-1.0.22` (versionCode 23; the stale picomatch exception in
  `mobile/npm-audit-exceptions.json` removed). Mobile code is unchanged since
  1.0.21, so no emulator run. Checks on the merged tree: pytest 1494 passed (9
  skipped), web tsc + 422 tests + build, lint 0 errors, mobile tsc + jest 490 +
  lint 0 errors, installer parse clean, `download-verify`, `winget-line`,
  `duckdns-migrate` and `update-verify` pass under Windows PowerShell 5.1, Pester
  93 of 93, pip and npm audit gates OK. CI, CodeQL and the Release run green; the
  release has Setup, APK, zip, SBOMs and `SHA256SUMS.txt`, and the downloaded
  Setup matches its checksum. Not done: a phone check of the 1.0.22 app (and how it
  answers a server with no account yet), Jon's update of the live server from
  Admin > Updates, and SignPath (application and `SIGNPATH_API_TOKEN`), so Setup
  is still unsigned.
- 2026-11-21 (Hermes, v1.0.23): released from `main` `ced2659`. PR #24
  (`fix/pg-nssm-direct`): under `winget install jonfuego.F7FIVE0` Setup hung
  for good, because its own `winget install PostgreSQL.PostgreSQL.16` waited for
  the outer winget. PostgreSQL and NSSM are now pinned direct downloads (see the
  pinned downloads rule) and Setup never calls winget; `download-verify.ps1`
  fails if install.ps1 does. FuegoTest VM from the "No F7FIVE0" snapshot: fresh
  silent install exits 0 in 19 min with both files from the pinned URLs and no
  winget process. Checks: installer parse clean, `download-verify`,
  `winget-line`, `duckdns-migrate`, `update-verify` pass under Windows
  PowerShell 5.1, Pester 93 of 93. Not done: a real winget install of a
  published release, and SmartScreen still stops an unsigned Setup under winget.
- 2026-11-21 (Hermes, v1.0.24): released from `main` `e53df86`. Merged `--no-ff`:
  `fix/car-resume` (PR #25), `fix/whats-new` (PR #26), `feat/seasons-and-hero`
  (PR #27) and `chore/app-1.0.24` (versionCode 25, `release-notes/1.0.24.md`).
  New rules above: car resume, release notes, season art, and *arr URLs kept
  out of logs and errors. The car-resume cause, from the live API log: Play on
  an ended episode seeked to ExoPlayer's unset time and restarted it from 0,
  which then overwrote the saved place; small 15 s steps back after a resume
  came from the car's skip-back button, not a saving bug. Emulator (x86_64 test
  build): podcast and music resume after a force-stop, take-over after the
  screen closed, ended episode not restarted. CodeQL on PR #27 found the *arr
  API key could reach the log through a failed art download's URL and error
  message (no key was in Jon's live logs); fixed before merge. Checks on the
  merged tree: pytest 1514 passed (9 skipped); web tsc, 433 tests, lint 0
  errors, build; mobile tsc, jest 521 in 67 suites, eslint 0 errors; npm and
  pip audit gates OK; installer parse clean, `download-verify`, `winget-line`,
  `duckdns-migrate`, `update-verify` pass, Pester 93 of 93. CI and CodeQL green
  with no new alerts; signed arm64 APK; the release has Setup, APK, zip, SBOMs
  and `SHA256SUMS.txt`, and its body starts with the 1.0.24 notes. Not done: an
  emulator rerun (same app code as PR #25's run), a clean-VM Setup (installer
  unchanged), Jon's car test, and Sonarr/TMDB season images against real
  services (tested with fake responses only).
