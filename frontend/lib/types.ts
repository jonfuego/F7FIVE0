// Shared response types mirroring backend/app/api/schemas.py.
// Kept hand-written so the frontend doesn't depend on a codegen step.

export type { QueueItem } from "./queue";

export type UserRole = "admin" | "member";

export type Me = {
  id: string;
  username: string;
  display_name: string;
  role: UserRole | string;
  is_active: boolean;
  created_at: string;
};

export type MediaFile = {
  id: string;
  path: string;
  container: string | null;
  size_bytes: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  audio_channels: number | null;
  width: number | null;
  height: number | null;
  duration_sec: number | null;
  bitrate_kbps: number | null;
  scan_state: "pending" | "ready" | "missing" | "error" | string;
  // The admin-pinned version of a movie or episode. Optional: older servers omit it.
  is_preferred?: boolean;
};

export type CastMember = {
  name: string | null;
  character: string | null;
  order: number | null;
  profile_path: string | null;
};

export type CrewMember = {
  name: string | null;
  profile_path: string | null;
};

export type Movie = {
  id: string;
  title: string;
  year: number | null;
  overview: string | null;
  runtime_min: number | null;
  poster_path: string | null;
  backdrop_path: string | null;
  tmdb_id: number | null;
  imdb_id: string | null;
  radarr_id: number | null;
  media_files: MediaFile[];
  genres: string[] | null;
  tagline: string | null;
  tmdb_rating: number | null;
  tmdb_vote_count: number | null;
  metadata_synced_at: string | null;
  metadata_status: string | null;
};

export type MovieDetail = Movie & {
  cast: CastMember[];
  directors: CrewMember[];
  // Manual sort override; null when the algorithmic article-strip is in effect.
  sort_title: string | null;
};

export type Series = {
  id: string;
  title: string;
  year: number | null;
  overview: string | null;
  poster_path: string | null;
  backdrop_path: string | null;
  tvdb_id: number | null;
  tmdb_id: number | null;
  sonarr_id: number | null;
};

export type Episode = {
  id: string;
  season_number: number;
  episode_number: number;
  title: string | null;
  overview: string | null;
  media_files: MediaFile[];
};

/** One season thumb on the show page. `poster_path` null means no season
 * picture (the thumb uses the show poster). */
export type SeasonSummary = {
  season_number: number;
  poster_path: string | null;
  episode_count: number;
};

export type SeriesDetail = Series & {
  episodes: Episode[];
  sort_title: string | null;
  // Older servers leave it out; the web then builds it from `episodes`.
  seasons?: SeasonSummary[];
};

export type ExternalLink = {
  kind: string;
  url: string;
};

export type Album = {
  id: string;
  artist_id: string;
  artist_name: string | null;
  title: string;
  release_date: string | null;
  cover_path: string | null;
  album_type: string | null;
  // MusicBrainz secondary types (Compilation, Live, ...). The artist page uses
  // them to place an album in the Discography.
  secondary_types?: string[];
  metadata_synced_at: string | null;
  metadata_status: string | null;
};

export type Track = {
  id: string;
  title: string;
  track_number: number | null;
  disc_number: number | null;
  duration_sec: number | null;
  media_files: MediaFile[];
};

export type AlbumDetail = Album & {
  tracks: Track[];
  secondary_types: string[];
  genres?: string[];
  // One or two sentences of the artist's bio for the Home hero; null or
  // missing when the artist has none.
  artist_bio_excerpt?: string | null;
  label: string | null;
  disambiguation: string | null;
  mb_rating: number | null;
  links: ExternalLink[];
};

export type SongRow = {
  id: string;
  title: string;
  track_number: number | null;
  disc_number: number | null;
  duration_sec: number | null;
  album_id: string;
  album_title: string;
  cover_path: string | null;
  artist_id: string;
  artist_name: string;
  media_files: MediaFile[];
};

export type MusicArtist = {
  id: string;
  name: string;
  image_path: string | null;
  album_count: number;
  country: string | null;
  artist_type: string | null;
  formed_year: number | null;
  disbanded_year: number | null;
  bio_source: string | null;
  metadata_synced_at: string | null;
  metadata_status: string | null;
};

export type MusicArtistDetail = MusicArtist & {
  albums: Album[];
  bio_text: string | null;
  links: ExternalLink[];
  sort_name: string | null;
};

export type MusicVideoArtist = {
  id: string;
  name: string;
  image_path: string | null;
  video_count: number;
};

export type MusicVideo = {
  id: string;
  release_id: string;
  title: string;
  year: number | null;
  disc_number: number;
  track_number: number | null;
  thumb_path: string | null;
  media_file_id: string | null;
  duration_sec: number | null;
};

export type MusicVideoRelease = {
  id: string;
  artist_id: string;
  title: string;
  release_year: number | null;
  release_date: string | null;
  cover_path: string | null;
  video_count: number;
  disc_count: number;
  sort_title: string | null;
  sort_year: number | null;
};

export type MusicVideoArtistDetail = MusicVideoArtist & {
  releases: MusicVideoRelease[];
};

export type MusicVideoReleaseDetail = MusicVideoRelease & {
  artist_name: string;
  videos: MusicVideo[];
};

export type RecentMusicVideo = {
  id: string;
  title: string;
  artist_name: string;
  release_id: string;
  release_title: string;
  thumb_path: string | null;
  media_file_id: string;
  added_at: string;
};

export type RecentItem = {
  kind: "movie" | "series" | "album";
  id: string;
  title: string;
  subtitle: string | null;
  year: number | null;
  poster_path: string | null;
  added_at: string;
};

export type SearchResult = {
  kind: "movie" | "series" | "album";
  id: string;
  title: string;
  subtitle: string | null;
  year: number | null;
  poster_path: string | null;
};

export type Progress = {
  media_file_id: string;
  position_sec: number;
  duration_sec: number | null;
  completed_at: string | null;
  updated_at: string;
};

export type ContinueWatchingItem = {
  kind: "movie" | "series" | "album" | "music_video_release";
  id: string;
  media_file_id: string;
  title: string;
  subtitle: string | null;
  year: number | null;
  poster_path: string | null;
  position_sec: number;
  duration_sec: number | null;
  updated_at: string;
};

export type AdminUser = Me;

export type ActiveTranscode = {
  id: string;
  user_id: string;
  user_display_name: string;
  media_file_id: string;
  title: string;
  variant: string;
  direct_play: boolean;
  started_at: string;
  bytes_served: number;
  // Latest ffmpeg realtime factor (encoded media time / wall time); null for
  // direct-play or before the first measurement. below_realtime_sec is how long
  // the encode has stayed under 1.0x, so the UI can flag a server that can't
  // keep up once it has been behind for 30s or more.
  speed: number | null;
  below_realtime_sec: number;
};

export type WatchHistoryRow = {
  id: string;
  user_id: string;
  user_display_name: string;
  media_file_id: string;
  title: string;
  started_at: string;
  ended_at: string | null;
  last_position_sec: number;
};

export type AdminSession = {
  id: string;
  user_id: string;
  username: string;
  display_name: string;
  device_label: string | null;
  client_type: string;
  created_at: string;
  last_seen_at: string | null;
  expires_at: string;
};

export type AuthEvent = {
  id: string;
  user_id: string | null;
  username: string | null;
  event: string;
  ip: string | null;
  user_agent: string | null;
  at: string;
};

export type ServerHealth = {
  transcode_cache_bytes: number;
  transcode_cache_max_bytes: number;
  cache_disk_free_bytes: number;
  cache_disk_total_bytes: number;
  art_disk_free_bytes: number;
  art_disk_total_bytes: number;
  open_transcode_sessions: number;
  last_sync_at: string | null;
};

// ---- Admin > Remote access --------------------------------------------------
export type RemoteAccessMethod = "tailscale" | "cloudflare" | "portforward" | "token";

export type RemoteAccessRunState =
  | "idle" | "queued" | "running" | "signin" | "restarting"
  | "succeeded" | "failed" | "cancelled";

export type RemoteAccessRun = {
  id: string | null;
  method: RemoteAccessMethod | "off" | null;
  host: string | null;
  state: RemoteAccessRunState;
  step: string | null;
  sign_in_url: string | null;
  sign_in_deadline: string | null;
  sign_in_seconds_left: number | null;
  public_url: string | null;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  log: string[];
};

export type RemoteAccessStatus = {
  available: boolean;
  method: RemoteAccessMethod | null;
  public_url: string | null;
  pending_public_url: string | null;
  reachable: boolean | null;
  tunnel_service: string | null;
  proxy_service: string | null;
  web_port: number;
  run: RemoteAccessRun;
};

// ---- Admin > Updates --------------------------------------------------------
export type UpdatePhase =
  | "idle" | "queued" | "downloading" | "verifying" | "backup" | "installing"
  | "health_check" | "rolling_back" | "done" | "rolled_back" | "failed";

export type UpdateRun = {
  id: string | null;
  phase: UpdatePhase;
  active: boolean;
  step: string | null;
  from_version: string | null;
  to_version: string | null;
  source: string | null;
  error: string | null;
  error_code: string | null;
  started_at: string | null;
  updated_at: string | null;
  finished_at: string | null;
  downloaded_bytes: number | null;
  total_bytes: number | null;
  phases: string[];
  log: string[];
};

export type UpdatesStatus = {
  installed_version: string;
  phone_app_version: string | null;
  latest_version: string | null;
  update_available: boolean;
  can_install: boolean;
  install_blocked: "no_checksums" | "no_setup" | "helper_unavailable" | "running" | null;
  // The latest release's whole page text.
  notes: string | null;
  // Page text of every version newer than the installed one, newest first
  // (just the latest when GitHub's release list couldn't be read). Missing
  // from an older server.
  release_notes?: { version: string; notes: string }[];
  checked_at: string | null;
  check_error: string | null;
  helper_available: boolean;
  signer_configured: boolean;
  rollback_ready: boolean;
  max_setup_mb: number;
  run: UpdateRun;
};

export type UpdateBadge = { update_available: boolean; latest_version: string | null };

// ---- Library folders (Admin > Library folders) -----------------------------
export type LibraryFolderKind = "movies" | "tv" | "music" | "music_videos" | "podcasts";

// Why the server can or can't open a folder. "ok", local-path reasons
// ("not_found" / "access_denied"), or the NAS reasons for a UNC share.
export type LibraryFolderReason =
  | "ok"
  | "not_found"
  | "access_denied"
  | "bad_credentials"
  | "unreachable"
  | "share_not_found"
  | "credential_conflict"
  | "account_blocked"
  | "error";

export type LibraryFolder = {
  path: string;
  // The server (as the account its services run under) can open it.
  reachable: boolean;
  reason: LibraryFolderReason;
  // For a UNC share, the NAS username saved for its server, or null.
  signed_in_as: string | null;
};

// One saved NAS sign-in (Admin > Library folders). No secret, ever.
export type NasCredential = {
  server: string;
  username: string;
  updated_at: string | null;
};

export type NasShareStatus = {
  share: string;
  reason: LibraryFolderReason;
  code: number;
};

export type NasSaveResult = {
  server: string;
  username: string;
  updated_at: string | null;
  shares: NasShareStatus[];
};

export type LibraryFoldersLibrary = {
  kind: LibraryFolderKind;
  label: string;
  folders: LibraryFolder[];
  /** Legacy API field name: an app key is set, but F7FIVE0 still scans the folders. */
  arr_managed: boolean;
};

export type LibraryFolders = {
  // "env": still read from LIBRARY_ROOT_* in .env; "admin": saved here.
  source: "env" | "admin";
  libraries: LibraryFoldersLibrary[];
};

// ---- Metadata settings (Admin > Metadata) ----------------------------------
export type TmdbKeyStatus = {
  configured: boolean;
  // "admin": saved on the Admin page; "env": from Setup (.env); null: none.
  source: "admin" | "env" | null;
  masked: string | null;
};

// Podcast Index (podcast search). The secret never comes back: only whether one
// is set.
export type PodcastIndexStatus = {
  configured: boolean;
  source: "admin" | "env" | null;
  key_masked: string | null;
  secret_set: boolean;
};

export type MetadataSettings = { tmdb: TmdbKeyStatus; podcastindex: PodcastIndexStatus };

export type TmdbKeyCheck = { ok: boolean; message: string };

// ---- Admin reminders (banner) -----------------------------------------------
export type AdminReminder = {
  id: string;
  title: string;
  body: string;
  action_label: string;
  action_href: string;
};

// ---- Intro/credits markers -------------------------------------------------
export type MediaMarker = {
  kind: "intro" | "credits";
  start_sec: number;
  end_sec: number;
};

// ---- Media requests --------------------------------------------------------
export type RequestKind = "movie" | "series";
export type RequestStatus = "pending" | "approved" | "denied" | "available";

export type RequestSearchResult = {
  kind: RequestKind;
  external_id: string;
  title: string;
  year: number | null;
  poster_url: string | null;
  overview: string | null;
  in_library: boolean;
  requested: boolean;
};

export type MediaRequest = {
  id: string;
  kind: RequestKind;
  title: string;
  year: number | null;
  external_id: string;
  poster_url: string | null;
  status: RequestStatus;
  note: string | null;
  created_at: string;
  resolved_at: string | null;
  approved_at: string | null;
  stuck: boolean;
  requested_by: string | null;
};

export type RequestNotification = {
  id: string;
  kind: "request_new" | "request_available" | "request_denied";
  title: string;
  body: string | null;
  request_id: string | null;
  created_at: string;
  read: boolean;
};
export type RequestNotifications = { unread: number; items: RequestNotification[] };

// ---- Unified overrides + Fix Match -----------------------------------------
// Wire types that mirror backend/app/api/schemas.py. The PATCH endpoint
// expects a partial body where each field has three states: omitted ->
// untouched, explicit null -> clear the override, non-null value -> set.
// TypeScript can't distinguish "key absent" from "key present with value
// undefined" in JSON.stringify, so always serialize via a helper that
// builds an object from only the dirty fields.

export type OverrideKind =
  | "movie"
  | "series"
  | "artist"
  | "album"
  | "track"
  | "music_video_release";

export type OverrideUpdate = {
  display_name?: string | null;
  sort_title?: string | null;
  tagline?: string | null;
  year?: number | null;
  runtime_min?: number | null;
  rating?: number | null;
};

export type OverrideOut = {
  kind: OverrideKind | string;
  entity_id: string;
  canonical: Record<string, unknown>;
  overrides: Record<string, unknown>;
  sort_title: string | null;
  external_id: { source: string; id: string } | null;
};

export type MatchCandidate = {
  source: string;
  ref: string;
  label: string;
  year: number | null;
  image_url: string | null;
  summary: string | null;
};

// GET /api/admin/match/{kind}/{id}/candidates. `notes` are friendly lines
// for the panel's callouts (a source that did not answer, or one not set
// up). Never raw error codes.
export type MatchCandidatesOut = {
  candidates: MatchCandidate[];
  notes: string[];
};

export type StreamStartRequest = {
  file_id: string;
  // Optional resume hint in seconds. The backend quantizes to a 10s bucket
  // and bakes it into the signed URL as `t=`. Only honored for HLS streams;
  // direct-play ignores it (the client seeks via byte-range instead).
  resume_sec?: number;
  // Rendition ceiling. On CPU-only servers it picks the one rendition the
  // stream carries (default 720p).
  quality?: "original" | "1080p" | "720p" | "480p";
  // "cast" mints a stream for a Cast receiver: its own encode (never shared
  // with this browser's own stream of the file) and a single rung. Default
  // "play".
  purpose?: "play" | "cast";
  // What this browser plays as-is (lib/playback-caps.ts). Lets the server
  // direct-play, for example, an H.264 + AAC MKV instead of transcoding it.
  client_caps?: {
    containers: string[];
    video_codecs: string[];
    audio_codecs: string[];
  };
};

export type StreamStart = {
  media_file_id: string;
  mode: "direct" | "hls";
  url: string;
  expires_at: string;
  variant: string | null;
  title: string | null;
  duration_sec: number | null;
  container: string | null;
  video_codec: string | null;
  audio_codec: string | null;
  width: number | null;
  height: number | null;
  // Track artwork + labels for the audio player. Populated only for
  // `kind == "track"` MediaFiles; null for movies and episodes.
  cover_path: string | null;
  artist_name: string | null;
  album_title: string | null;
  // The TRUE source position the caller resumed at (seconds). Used for
  // reporting the real position, not for mapping the element clock.
  offset_sec?: number;
  // Where the HLS encode actually begins (seconds). The element clock reads 0
  // at this source second, so add this to <video>.currentTime to get source
  // time. Equals offset_sec on an on-bucket resume; 0 for direct play. Falls
  // back to offset_sec when an older backend omits it.
  timeline_offset_sec?: number;
  // Seconds to seek forward WITHIN the stream after it loads, to land on the
  // exact requested second despite the bucketed encode start. 0 usually.
  seek_within_sec?: number;
};

// ---- *arr settings (Admin > Radarr, Sonarr and Lidarr) ----------------------
// The API key is write-only: the server sends has_key and a masked tail, never
// the key.
export type ArrAppId = "radarr" | "sonarr" | "lidarr";

export type ArrAppSettings = {
  app: ArrAppId;
  label: string;
  configured: boolean;
  // "admin": saved on the Admin page; "env": from Setup (.env); null: no key.
  key_source: "admin" | "env" | null;
  has_key: boolean;
  masked: string | null;
  url: string;
  url_source: "admin" | "env";
  // Radarr and Sonarr only (approved Requests land in this profile and folder).
  supports_requests: boolean;
  quality_profile_id: number | null;
  quality_profile_source: "admin" | "env" | null;
  root_folder: string | null;
  root_folder_source: "admin" | "env" | null;
};

export type ArrSettings = { apps: ArrAppSettings[] };

export type ArrOptions = {
  profiles: { id: number; name: string }[];
  root_folders: { path: string; free_space: number | null }[];
  error: string | null;
};

export type ArrTestResult = {
  ok: boolean;
  message: string;
  version: string | null;
  options: ArrOptions | null;
};

export type ArrWebhook = {
  has_token: boolean;
  source: "admin" | "env" | null;
  token: string | null;
  // App name -> path on this server, like /api/webhooks/radarr.
  paths: Record<ArrAppId, string>;
  // Addresses the server knows for itself (home network, public).
  base_urls: { label: string; url: string }[];
};

// ---- Podcasts -----------------------------------------------------------------
// Descriptions are plain text (the server strips tags): render them as text,
// never as HTML.
export type PodcastEpisodeState =
  | { kind: "new" }
  | { kind: "in_progress"; position_sec: number }
  | { kind: "played" };

export type PodcastShow = {
  id: string;
  title: string;
  author: string | null;
  description: string | null;
  feed_url: string | null;
  source: "feed" | "local";
  art_url: string | null;
  subscribed: boolean;
  auto_download: boolean;
  episode_count: number;
  files_on_server: number;
  last_checked_at: string | null;
  last_error: string | null;
};

export type PodcastEpisode = {
  id: string;
  podcast_id: string;
  podcast_title: string;
  art_url: string | null;
  title: string;
  description: string | null;
  published_at: string | null;
  duration_sec: number | null;
  season: number | null;
  episode: number | null;
  is_video: boolean;
  has_file: boolean;
  downloaded_by_f7five0: boolean;
  container: string | null;
  has_chapters: boolean;
  state: PodcastEpisodeState;
};

export type PodcastHome = {
  in_progress: PodcastEpisode[];
  mine: PodcastShow[];
  on_server: PodcastShow[];
};

export type PodcastDetail = {
  podcast: PodcastShow;
  episodes: PodcastEpisode[];
  total: number;
  /** The episode named by `?episode=`, wherever it sits; null when not asked for or not this show's. */
  focus?: PodcastEpisode | null;
};

export type PodcastSearchResult = {
  title: string;
  author: string;
  art_url: string | null;
  feed_url: string;
  provider: "podcastindex" | "itunes" | string;
};

export type PodcastSearch = { provider: string; results: PodcastSearchResult[] };

export type PodcastStreamStart = {
  episode_id: string;
  url: string;
  expires_at: string;
  title: string;
  podcast_title: string;
  duration_sec: number | null;
  container: string | null;
  source: "server_file" | "publisher";
  cover_path: string | null;
  art_url: string | null;
  position_sec: number;
};

export type PodcastProgress = {
  episode_id: string;
  position_sec: number;
  duration_sec: number | null;
  state: PodcastEpisodeState;
};

export type PodcastOpmlResult = { added: number; already: number; failed: number };


// ---- Path mappings (Admin > Library folders) ----------------------------------------
export type PathMapping = { src: string; dst: string };

export type PathMappings = {
  mappings: PathMapping[];
  /** Rules from PATH_REWRITE_RULES in .env: shown, not editable. */
  env_rules: PathMapping[];
  /** Set by a save: stored paths rewritten, and rows merged. */
  rewritten: number;
  merged: number;
};

export type ArrRoot = {
  app: string;
  label: string;
  path: string;
  translated: string;
  mapped: boolean;
  reachable: boolean;
  drive: string | null;
};

export type ArrRoots = {
  roots: ArrRoot[];
  errors: { app: string; label: string; error: string }[];
};
