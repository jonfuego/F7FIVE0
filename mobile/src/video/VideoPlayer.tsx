import { useQuery } from "@tanstack/react-query";
import {
  Check,
  ChevronDown,
  MessageCircle,
  Pause,
  Play,
  SkipBack,
  SkipForward,
  SlidersHorizontal,
} from "lucide-react-native";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  useTVEventHandler,
  View,
} from "react-native";
import Video, {
  OnProgressData,
  SelectedTrackType,
  SelectedVideoTrackType,
  TextTrackType,
  VideoRef,
} from "react-native-video";
import type { ISO639_1, SelectedTrack, TextTracks } from "react-native-video";

import { fetchMarkers, fetchMediaStreams, fetchNextEpisode, startStream } from "@/api/media";
import type { StreamQuality, StreamStart, SubtitleChoice } from "@/api/types";
import {
  castStartTime,
  castingLabel,
  CastButton,
  isCasting,
  localResumePosition,
  receiverAbsPosition,
  shouldRecoverLocally,
  useCast,
  useCastReceiver,
} from "@/cast";
import { useDownloads } from "@/download/DownloadProvider";
import { useApi } from "@/state/auth";
import { deviceName, IS_TV } from "@/state/config";
import { getSetting, setSetting } from "@/state/settings";
import { colors, fonts, MIN_TOUCH, radius, spacing, typography } from "@/state/theme";
import { Icon } from "@/ui/Icon";
import { IconButton } from "@/ui/IconButton";
import { Scrubber } from "@/ui/Scrubber";
import {
  audioLabel,
  defaultAudioIndex,
  QUALITIES,
  qualityLabel,
  subtitleLabel,
} from "./streamChoices";
import { pinnedVideoTrack, type PinnedTrack } from "./rungPin";
import { controlsMayAutoShow, initialControlsVisible } from "./tvAutoStart";
import { remoteActions, type RemoteEvent } from "./tvRemote";
import { createHoldSeek, runRemoteAction, type HoldSeek, type RemoteIO } from "./tvRemoteRunner";
import { panelSections, panelTitle, playerBackLayers, preferredRowKey, trackSummary, type PanelPick, type TvPanel } from "./tvPlayerModel";
import { TVOptionsPanel, TVPlayerControls, TVPlayerError, TVUpNextCard, useTVPlayerBack } from "./tvPlayerUi";
import { activeMarker, clampSeek, formatClock, hlsBaseOffset, upNextState } from "./transport";
import { skipButton, upNextAllowed, type SkipAction } from "./roomPlayerGate";
import { videoController } from "@/player/playerController";
import { RoomMemberStrip } from "@/room/RoomMemberStrip";
import { ReactionBurst, RoomChatSheet } from "@/room/RoomChatSheet";
import { useRoom } from "@/room/RoomContext";
import { TVRoomChatStrip } from "@/room/TVRoomChatStrip";
import { useRoomPlayback } from "@/room/useRoomPlayback";

interface VideoPlayerProps {
  mediaFileId: string;
  resumeSec?: number;
  onClose: () => void;
  /** Play another media file in place (Up Next auto-advance, crit 37). */
  onPlayNext?: (mediaFileId: string) => void;
  /** TV: this episode began by itself after the previous one; keep the controls hidden until a remote key. */
  autoStarted?: boolean;
}

const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 2] as const;

const PROGRESS_INTERVAL_SEC = 15;

/** Per-device quality setting key (crit 41: quality remembered per device). The
 * device name namespaces it so a shared account keeps distinct choices per
 * phone/TV. Not a token, so AsyncStorage via SETTINGS is fine. */
function qualitySettingKey(): string {
  return `videoQuality:${deviceName()}`;
}

/** Full-screen video player on react-native-video, ported from the PWA's
 * VideoTransport + Player: scrubber with time, back 10 s / forward 30 s,
 * play/pause, auto-hiding controls (crit 8); Skip intro from /api/markers; a
 * Plex-style Up Next countdown driven by the credits marker that then plays the
 * next episode's media file (crit 37); subtitle / audio / quality / speed
 * pickers (crit 41). Resumes from saved progress (HLS resume offsets are
 * bucketed server-side, so the timeline is re-based), reports progress every
 * 15 s, re-signs once on a load error and whenever a picker choice changes. */
export function VideoPlayer({ mediaFileId, resumeSec = 0, onClose, onPlayNext, autoStarted = false }: VideoPlayerProps): React.ReactElement {
  const api = useApi();
  const cast = useCast();
  const receiver = useCastReceiver();
  const receiverSeek = receiver.seek;
  const downloads = useDownloads();
  const downloadsRef = useRef(downloads);
  downloadsRef.current = downloads;
  const ref = useRef<VideoRef>(null);
  const [stream, setStream] = useState<StreamStart | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);
  const [controlsVisible, setControlsVisible] = useState(initialControlsVisible(autoStarted));
  // TV: set by the first remote key; until then an auto-started episode keeps its controls hidden.
  const remoteTouched = useRef(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const pausedRef = useRef(false);
  pausedRef.current = paused;
  const pickerOpenRef = useRef(false);
  pickerOpenRef.current = pickerOpen;
  // TV only: the options panel in view, the button that opened it (it takes focus back), whether the
  // remote is on the seek row, and when the last seek happened (the held-key seek timer is made below).
  const [tvPanel, setTvPanel] = useState<TvPanel | null>(null);
  const [returnFocusTo, setReturnFocusTo] = useState<TvPanel | null>(null);
  const tvPanelRef = useRef<TvPanel | null>(null);
  tvPanelRef.current = tvPanel;
  const seekZoneRef = useRef(false);
  const lastSeekAt = useRef(0);
  const recovered = useRef(false);
  const lastReport = useRef(0);
  const positionRef = useRef(resumeSec);
  const hideTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Absolute playhead (source seconds) and the HLS base offset of the current
  // stream: HLS resumes start the timeline at the server's 10 s bucket.
  const [position, setPosition] = useState(resumeSec);
  const [seekable, setSeekable] = useState(0);
  const requestedResume = useRef(resumeSec);
  const [rate, setRate] = useState(1);
  const [upNextDismissed, setUpNextDismissed] = useState(false);
  const advanced = useRef(false);
  // The cast stream the receiver is playing, set only once the hand-off worked.
  // While it is set and a session is up, this phone is a remote control: no
  // local Video is mounted and nothing here fetches the movie.
  // The one rung the local player holds (see rungPin.ts), read from its tracks
  // once the stream loads.
  const [pinned, setPinned] = useState<PinnedTrack | null>(null);
  const [castStream, setCastStream] = useState<StreamStart | null>(null);
  const castStreamRef = useRef<StreamStart | null>(null);
  castStreamRef.current = castStream;
  const casting = isCasting(cast.isConnected, castStream !== null);
  const castingRef = useRef(false);
  castingRef.current = casting;
  const connectedRef = useRef(false);
  connectedRef.current = cast.isConnected;
  // The receiver's last reported place in its stream. The session (and with it
  // the position hook) is gone by the time we learn it ended, so keep the last
  // good value.
  const lastReceiverPos = useRef<number | null>(null);

  // Picker state.
  const [quality, setQuality] = useState<StreamQuality>("original");
  // The first stream request waits for the remembered quality so it is signed
  // once, not once with the default and again with the saved value.
  const [qualityReady, setQualityReady] = useState(false);
  // Only an explicit user pick re-signs the stream. The container default is
  // derived for display and never triggers a second /stream/start (that swap
  // restarted the player and doubled start-up time).
  const [pickedAudio, setPickedAudio] = useState<number | undefined>(undefined);
  const [subtitle, setSubtitle] = useState<SubtitleChoice>("off");

  const streams = useQuery({
    queryKey: ["streams", mediaFileId],
    queryFn: () => fetchMediaStreams(api, mediaFileId),
    staleTime: 60 * 60 * 1000,
  });
  const markers = useQuery({
    queryKey: ["markers", mediaFileId],
    queryFn: () => fetchMarkers(api, mediaFileId),
    staleTime: 60 * 60 * 1000,
  });
  const nextEp = useQuery({
    queryKey: ["next-episode", mediaFileId],
    queryFn: () => fetchNextEpisode(api, mediaFileId),
    staleTime: 5 * 60 * 1000,
  });

  // Load the remembered per-device quality before the first stream request.
  useEffect(() => {
    let alive = true;
    void getSetting<StreamQuality>(qualitySettingKey(), "original")
      .then((q) => {
        if (alive) setQuality(q);
      })
      .finally(() => {
        if (alive) setQualityReady(true);
      });
    return () => {
      alive = false;
    };
  }, []);
  const audioIndex = pickedAudio ?? (streams.data ? defaultAudioIndex(streams.data.audio) : undefined);

  const loadUrl = useCallback(async () => {
    setError(null);
    // A downloaded file plays from local storage (offline or not): direct
    // play, absolute timeline, no signed URL to expire.
    const local = downloadsRef.current.itemFor(mediaFileId);
    if (local?.localPath) {
      requestedResume.current = Math.floor(positionRef.current);
      setStream({
        media_file_id: mediaFileId,
        mode: "direct",
        url: local.localPath,
        expires_at: "",
        title: local.title,
        duration_sec: local.meta?.durationSec ?? null,
      });
      return;
    }
    try {
      requestedResume.current = Math.floor(positionRef.current);
      const s = await startStream(api, mediaFileId, requestedResume.current, {
        audioTrackIndex: pickedAudio,
        subtitle,
        quality,
      });
      setStream(s);
    } catch {
      setError("Couldn't start playback.");
    }
  }, [api, mediaFileId, pickedAudio, subtitle, quality]);

  useEffect(() => {
    if (!qualityReady) return;
    void loadUrl();
  }, [loadUrl, qualityReady]);

  // HLS transcodes are reaped after ~90 s without requests (e.g. while paused).
  // While casting it is the cast stream that needs the ping; the phone's own
  // stream is not being read, so it is left to expire.
  const liveStream = casting ? castStream : stream;
  useEffect(() => {
    if (!liveStream || liveStream.mode !== "hls") return;
    const keepaliveUrl = liveStream.url.replace(/\/stream\/hls\/[^?]+/, `/stream/keepalive/${mediaFileId}`);
    const timer = setInterval(() => {
      void fetch(keepaliveUrl, { method: "GET" }).catch(() => undefined);
    }, 30_000);
    return () => clearInterval(timer);
  }, [liveStream, mediaFileId]);

  const scheduleHide = useCallback(() => {
    if (hideTimer.current) clearTimeout(hideTimer.current);
    // 5 s like Plex; never while paused or while the options sheet is open.
    hideTimer.current = setTimeout(() => {
      if (!pausedRef.current && !pickerOpenRef.current && !tvPanelRef.current) setControlsVisible(false);
    }, 5000);
  }, []);

  useEffect(() => {
    scheduleHide();
    return () => {
      if (hideTimer.current) clearTimeout(hideTimer.current);
    };
  }, [scheduleHide]);

  const base = stream ? hlsBaseOffset(stream.mode, requestedResume.current) : 0;
  const duration = stream?.duration_sec && stream.duration_sec > 0 ? stream.duration_sec : base + seekable;

  const onProgress = useCallback(
    (data: OnProgressData) => {
      // TV: a progress tick just after a remote seek still carries the old position; taking it would
      // snap the playhead back under a held Left / Right.
      if (IS_TV && Date.now() - lastSeekAt.current < 1500) return;
      const abs = data.currentTime + base;
      positionRef.current = abs;
      setPosition(abs);
      if (data.seekableDuration > 0) setSeekable(data.seekableDuration);
      if (Math.abs(abs - lastReport.current) >= PROGRESS_INTERVAL_SEC) {
        lastReport.current = abs;
        const total = stream?.duration_sec ?? (data.seekableDuration >= 1 ? base + data.seekableDuration : undefined);
        if (!downloadsRef.current.online) {
          // Offline: queue the progress; it flushes when the network returns.
          downloadsRef.current.bufferOffline({
            kind: "progress",
            mediaFileId,
            positionSec: Math.floor(abs),
            durationSec: total ? Math.floor(total) : undefined,
            at: Date.now(),
          });
          return;
        }
        void api
          .request(`/api/progress/${mediaFileId}`, {
            method: "PUT",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({
              position_sec: Math.floor(abs),
              duration_sec: total ? Math.floor(total) : undefined,
            }),
          })
          .catch(() => {});
      }
    },
    [api, mediaFileId, base, stream],
  );

  /** Seek to an absolute source second (re-based for HLS resumes). While
   * casting the receiver does the seeking, inside its own stream. */
  const seekAbs = useCallback(
    (absSec: number) => {
      const cs = castStreamRef.current;
      if (castingRef.current && cs) {
        const csBase = cs.mode === "hls" ? cs.timeline_offset_sec ?? 0 : 0;
        const target = clampSeek(absSec, duration, csBase);
        positionRef.current = target;
        setPosition(target);
        void receiverSeek(target - csBase).catch(() => undefined);
        return;
      }
      const target = clampSeek(absSec, duration, base);
      positionRef.current = target;
      setPosition(target);
      lastSeekAt.current = Date.now();
      ref.current?.seek(target - base);
    },
    [duration, base, receiverSeek],
  );

  const seekAbsRef = useRef(seekAbs);
  seekAbsRef.current = seekAbs;

  // Uniform player controller (item 8c). Groundwork so a future watch-together
  // room can command this player (play/pause/seek/setRate) and read its
  // position without knowing it is react-native-video. Behavior is unchanged:
  // play/pause flip the same `paused` state and seek reuses seekAbs. Deps are
  // read through refs/callbacks so the controller identity stays stable.
  const baseRef = useRef(base);
  baseRef.current = base;
  const controller = useMemo(
    () =>
      videoController({
        getRef: () => ref.current,
        getBase: () => baseRef.current,
        getPosition: () => positionRef.current,
        getPaused: () => pausedRef.current,
        setPaused,
        setRate,
      }),
    [],
  );
  // Watch Together (spec Range C): in a room playing this title the room drives the
  // controller (rate nudge, seek, ready / buffering / catching_up reports); the
  // transport sends room commands with control and is read-only without. Cast is
  // hidden in a room (Q8), so the room only ever drives the local player.
  const room = useRoomPlayback({
    mediaFileId,
    controller,
    seekAbs: (sec) => seekAbsRef.current(sec),
    offsetSec: () => baseRef.current,
    restartAt: (sec) => {
      positionRef.current = sec;
      setPosition(sec);
      recovered.current = false;
      void loadUrlRef.current();
    },
    ready: !!stream && !casting && !error,
    onFollowMedia: onPlayNext,
  });
  // Any open room counts (even one still on another title, which this player is about to follow): the
  // player's own surfaces then never advance or seek it locally (Checker B-1; roomPlayerGate.ts).
  const inRoom = room.bound;
  // Chat and reactions (Range D): the phone's sheet and the TV's read-only strip.
  const roomCtx = useRoom();
  const [chatOpen, setChatOpen] = useState(false);
  const roomChat = roomCtx.view.chat;
  const roomNames = useMemo(
    () => new Map((room.snapshot?.members ?? []).map((m) => [m.id, m.display_name])),
    [room.snapshot?.members],
  );
  const pruneReactions = roomCtx.actions?.pruneReactions;
  useEffect(() => {
    if (!inRoom || !pruneReactions) return;
    const t = setInterval(() => pruneReactions(), 1000);
    return () => clearInterval(t);
  }, [inRoom, pruneReactions]);
  useEffect(() => {
    if (!inRoom) setChatOpen(false);
  }, [inRoom]);
  const inRoomRef = useRef(inRoom);
  inRoomRef.current = inRoom;
  const roomRef = useRef(room);
  roomRef.current = room;
  const loadUrlRef = useRef(loadUrl);
  loadUrlRef.current = loadUrl;
  /** The transport's play/pause: a room command in a room (nothing without control). */
  const userTogglePause = useCallback(() => {
    if (inRoomRef.current) {
      roomRef.current.command(pausedRef.current ? "play" : "pause");
      return;
    }
    setPaused((p) => !p);
  }, []);
  /** The transport's seek (absolute source seconds): a room command in a room. */
  const userSeek = useCallback((absSec: number) => {
    if (inRoomRef.current) {
      roomRef.current.command("seek", absSec);
      return;
    }
    seekAbsRef.current(absSec);
  }, []);

  const next = nextEp.data ?? null;
  // In a room there is no Up Next card and nothing advances by itself (A7): the countdown never starts.
  const roomGate = { bound: inRoom, hasControl: room.mode === "room_control" };
  const upNext = upNextState(position, markers.data, upNextAllowed(roomGate) && !!next && !!onPlayNext);
  const marker = activeMarker(position, markers.data);

  /** The local Up Next advance. Never in a room: there the room's `next` moves everyone. */
  const advance = useCallback(() => {
    if (inRoomRef.current || advanced.current || !next || !onPlayNext) return;
    advanced.current = true;
    onPlayNext(next.media_file_id);
  }, [next, onPlayNext]);

  // Auto-advance when the credits countdown reaches zero.
  useEffect(() => {
    if (upNext.show && !upNextDismissed && upNext.secondsLeft === 0) advance();
  }, [upNext.show, upNext.secondsLeft, upNextDismissed, advance]);

  // Cast hand-off. When a receiver connects, mint a fresh signed URL with
  // purpose:"cast" (the server gives it its own encode and a single rung, so it
  // never fights the phone's own stream) and load it, carrying the current
  // position over. Once the receiver has it, the local Video is unmounted. If
  // the hand-off fails the phone keeps playing. On disconnect, resume locally
  // at wherever the receiver left off.
  const castedRef = useRef(false);
  const castVideoNow = useCallback(async () => {
    try {
      const at = Math.floor(positionRef.current);
      const s = await startStream(api, mediaFileId, at, {
        audioTrackIndex: pickedAudio,
        subtitle,
        quality,
        purpose: "cast",
      });
      const ok = await cast.castVideo({
        url: s.url,
        mode: s.mode,
        title: s.title ?? stream?.title ?? undefined,
        artUrl: s.art_url ?? undefined,
        startPositionSec: castStartTime(at, s.mode, s.timeline_offset_sec),
        isMovie: true,
      });
      if (ok && connectedRef.current) {
        lastReceiverPos.current = null;
        setPaused(false);
        setCastStream(s);
      }
    } catch {
      // Keep playing locally if the hand-off fails.
    }
  }, [api, mediaFileId, pickedAudio, subtitle, quality, cast, stream]);

  // Track the receiver's place so it survives the session ending.
  useEffect(() => {
    if (!casting || !castStream) return;
    const abs = receiverAbsPosition(receiver.streamPosition, castStream.mode, castStream.timeline_offset_sec);
    if (abs === null) return;
    lastReceiverPos.current = receiver.streamPosition;
    positionRef.current = abs;
    setPosition(abs);
  }, [casting, castStream, receiver.streamPosition]);

  useEffect(() => {
    if (cast.isConnected && !castedRef.current) {
      castedRef.current = true;
      void castVideoNow();
    } else if (!cast.isConnected && castedRef.current) {
      castedRef.current = false;
      const cs = castStreamRef.current;
      if (cs) {
        // Session ended while the receiver had the movie: pick up locally at
        // the receiver's last place (the phone's own place if it never
        // reported one), then re-sign so the local stream starts there.
        const abs = localResumePosition(
          receiverAbsPosition(lastReceiverPos.current, cs.mode, cs.timeline_offset_sec),
          positionRef.current,
          duration,
        );
        lastReceiverPos.current = null;
        positionRef.current = abs;
        setPosition(abs);
        recovered.current = false;
        setCastStream(null);
        setStream(null);
        setPaused(false);
        void loadUrl();
      }
    }
  }, [cast.isConnected, castVideoNow, duration, loadUrl]);

  const onError = useCallback(async () => {
    // A receiver has the movie: a stray local error must not start another
    // stream (it used to, mid-cast).
    if (!shouldRecoverLocally(castingRef.current)) return;
    if (recovered.current) {
      setError("Playback failed.");
      return;
    }
    recovered.current = true;
    await loadUrl();
  }, [loadUrl]);

  const toggleControls = useCallback(() => {
    setControlsVisible((v) => !v);
    scheduleHide();
  }, [scheduleHide]);

  // TV remote (src/video/tvRemote.ts): Centre and Play/Pause toggle, Left / Right seek 10 s and a held
  // key repeats, any key brings hidden controls back, and with the controls up the arrows move focus
  // between the seek row and the track buttons. Phones never get these events.
  const controlsVisibleRef = useRef(controlsVisible);
  controlsVisibleRef.current = controlsVisible;
  const upNextShowingRef = useRef(false);
  const holdSeek = useRef<HoldSeek | null>(null);
  if (holdSeek.current === null) {
    holdSeek.current = createHoldSeek((delta) => seekAbsRef.current(positionRef.current + delta));
  }
  useEffect(() => () => holdSeek.current?.stop(), []);
  const remoteIO = useMemo<RemoteIO>(
    () => ({
      show: () => {
        setControlsVisible(true);
        scheduleHide();
      },
      kick: scheduleHide,
      togglePause: () => setPaused((p) => !p),
      setPaused,
      seekBy: (delta) => seekAbsRef.current(positionRef.current + delta),
      startHold: (delta) => holdSeek.current?.start(delta),
      stopHold: () => holdSeek.current?.stop(),
      roomCommand: (c) => {
        const rm = roomRef.current;
        if (c.cmd === "toggle") rm.command(pausedRef.current ? "play" : "pause");
        else if (c.cmd === "seekBy") rm.command("seek", positionRef.current + c.deltaSec);
        else rm.command(c.cmd);
      },
    }),
    [scheduleHide],
  );
  const onRemoteEvent = useCallback(
    (evt: RemoteEvent) => {
      if (!IS_TV || castingRef.current) return;
      remoteTouched.current = true;
      const actions = remoteActions(evt, {
        controlsVisible: controlsVisibleRef.current,
        seekZone: seekZoneRef.current,
        focusOwned: tvPanelRef.current !== null || upNextShowingRef.current,
        room: inRoomRef.current ? { hasControl: roomRef.current.mode === "room_control" } : null,
      });
      for (const a of actions) runRemoteAction(a, remoteIO);
    },
    [remoteIO],
  );
  useTVEventHandler(onRemoteEvent);

  // Apply a picker change: persist quality per device, then re-sign (audio and
  // quality force a new remux; subtitles that are burned/off also re-sign).
  const applyChoices = useCallback(
    (next: { quality?: StreamQuality; audioIndex?: number; subtitle?: SubtitleChoice }) => {
      recovered.current = false;
      if (next.quality !== undefined) {
        setQuality(next.quality);
        void setSetting(qualitySettingKey(), next.quality);
      }
      if (next.audioIndex !== undefined) setPickedAudio(next.audioIndex);
      if (next.subtitle !== undefined) setSubtitle(next.subtitle);
      // loadUrl re-runs via its dependency change.
    },
    [],
  );

  // TV: the options panel (subtitles, audio, quality and speed) and its pick.
  const openTvPanel = useCallback(
    (p: TvPanel) => {
      setReturnFocusTo(null);
      setTvPanel(p);
      setControlsVisible(true);
    },
    [],
  );
  const closeTvPanel = useCallback(() => {
    setReturnFocusTo(tvPanelRef.current);
    setTvPanel(null);
    scheduleHide();
  }, [scheduleHide]);
  const pickTvOption = useCallback(
    (pick: PanelPick) => {
      if (pick.type === "subtitle") applyChoices({ subtitle: pick.value });
      else if (pick.type === "audio") applyChoices({ audioIndex: pick.index });
      else if (pick.type === "quality") applyChoices({ quality: pick.value });
      else setRate(pick.value);
      closeTvPanel();
    },
    [applyChoices, closeTvPanel],
  );

  // Build the react-native-video textTracks list from the streams that carry a
  // signed .vtt URL (or a constructed one). Selecting a numeric subtitle shows
  // that side-loaded text track; burn-in / off are handled server-side.
  const textTracks = useMemo<TextTracks>(() => {
    const subs = streams.data?.subtitles ?? [];
    const out: TextTracks = [];
    subs.forEach((s) => {
      const uri = s.vtt_url ?? undefined;
      if (!uri) return;
      out.push({
        title: subtitleLabel(s),
        language: (s.language ?? "en") as ISO639_1,
        type: TextTrackType.VTT,
        uri,
      });
    });
    return out;
  }, [streams.data]);

  const selectedTextTrack = useMemo<SelectedTrack>(() => {
    if (typeof subtitle !== "number") return { type: SelectedTrackType.DISABLED };
    return { type: SelectedTrackType.INDEX, value: subtitle };
  }, [subtitle]);

  // TV only: Back closes the options panel, then the Up Next card, then the controls, then the player
  // (src/video/tvPlayerModel.ts). The phone's stub does nothing and leaves Back to the navigator.
  const upNextVisible = upNext.show && !upNextDismissed && !!next;
  upNextShowingRef.current = IS_TV && upNextVisible;
  // Skip intro / Skip credits (phone and TV): local outside a room, a room command with control, not
  // rendered without control (roomPlayerGate.ts).
  const skip = skipButton(marker, roomGate, {
    hasNext: !!next,
    canAdvanceLocally: !!next && !!onPlayNext,
    upNextShowing: upNextVisible,
  });
  const runSkip = (a: SkipAction): void => {
    if (a.kind === "roomSeek") room.command("seek", a.sec);
    else if (a.kind === "roomNext") room.command("next");
    else if (inRoomRef.current) return;
    else if (a.kind === "advance") advance();
    else seekAbs(a.sec);
  };
  useTVPlayerBack(
    playerBackLayers({
      panel: tvPanel,
      upNextVisible: upNextShowingRef.current,
      controlsVisible,
      closePanel: closeTvPanel,
      dismissUpNext: () => setUpNextDismissed(true),
      hideControls: () => setControlsVisible(false),
      closePlayer: onClose,
    }),
  );
  // The TV's Skip intro / Skip credits button lives in the controls, so bring them up when one begins.
  const markerKind = marker?.kind ?? null;
  useEffect(() => {
    if (!IS_TV || !markerKind) return;
    if (controlsMayAutoShow(autoStarted, remoteTouched.current)) setControlsVisible(true);
    scheduleHide();
  }, [markerKind, scheduleHide, autoStarted]);
  const tvPanelState = {
    subtitles: streams.data?.subtitles ?? [],
    audio: streams.data?.audio ?? [],
    subtitle,
    audioIndex,
    quality,
    rate,
  };

  if (error) {
    if (IS_TV && TVPlayerError) {
      return (
        <TVPlayerError
          message={error}
          onRetry={() => {
            recovered.current = false;
            void loadUrl();
          }}
          onClose={onClose}
        />
      );
    }
    return (
      <View style={styles.center}>
        <Text style={styles.errText}>{error}</Text>
        <Pressable
          onPress={() => {
            recovered.current = false;
            void loadUrl();
          }}
          accessibilityRole="button"
          accessibilityLabel="Retry"
          style={styles.retry}
        >
          <Text style={styles.retryText}>Retry</Text>
        </Pressable>
        <Pressable onPress={onClose} accessibilityRole="button" accessibilityLabel="Close">
          <Text style={styles.close}>Close</Text>
        </Pressable>
      </View>
    );
  }

  if (!stream) {
    return (
      <View style={styles.center}>
        <ActivityIndicator size="large" color={colors.accent} />
      </View>
    );
  }

  return (
    // On a TV the picture is not a touch target: nothing here may take focus, so Select reaches the
    // remote handler (and the controls' own buttons) and never a second toggle from this view.
    <Pressable style={styles.fill} onPress={toggleControls} focusable={IS_TV ? false : undefined}>
      {casting ? (
        <View style={styles.castPanel} accessibilityLabel={castingLabel(receiver.deviceName)}>
          <Text style={styles.castLabel}>{castingLabel(receiver.deviceName)}</Text>
          <Text style={styles.castTitle} numberOfLines={2}>
            {stream.title ?? castStream?.title ?? ""}
          </Text>
        </View>
      ) : (
        <Video
          ref={ref}
          source={{ uri: stream.url }}
          style={styles.fill}
          resizeMode="contain"
          paused={paused}
          onProgress={onProgress}
          onError={onError}
          selectedVideoTrack={
            stream.mode === "hls" && pinned
              ? { type: SelectedVideoTrackType.RESOLUTION, value: pinned.value }
              : undefined
          }
          onLoad={(d) => {
            // Show the controls when the picture starts: the hide timer runs
            // from mount, so a slow start used to hide them before the first
            // frame. After a TV auto-start they wait for a remote key instead.
            if (controlsMayAutoShow(autoStarted, remoteTouched.current)) setControlsVisible(true);
            scheduleHide();
            if (stream.mode === "hls") setPinned(pinnedVideoTrack(d.videoTracks));
            if (d.duration > 0) setSeekable(d.duration);
            const rel = positionRef.current - base;
            if (rel > 0) ref.current?.seek(rel);
          }}
          onBuffer={({ isBuffering }) => controller.emitter.emit("buffering", isBuffering)}
          onEnd={() => {
            controller.emitter.emit("ended", undefined);
            // In a room the controller's Skip credits sends the room's `next`, which moves everyone.
            if (!inRoomRef.current) advance();
          }}
          rate={rate}
          progressUpdateInterval={1000}
          enterPictureInPictureOnLeave
          controls={false}
          playInBackground={false}
          textTracks={textTracks.length > 0 ? textTracks : undefined}
          selectedTextTrack={selectedTextTrack}
        />
      )}
      {/* Tap target over the picture. Since react-native-video 6.16 the
          Android view (media3 PlayerView) swallows taps, so a Pressable around
          <Video> never sees them (upstream issue 4750) and the controls could
          not be brought back once hidden. A tap on this plain view bubbles to
          the Pressable above. collapsable={false} keeps Android from
          flattening it away. */}
      <View style={StyleSheet.absoluteFill} collapsable={false} />
      {inRoom && room.snapshot && controlsVisible ? (
        <View style={IS_TV ? styles.roomStripTv : styles.roomStrip} pointerEvents="none">
          <RoomMemberStrip snapshot={room.snapshot} size={IS_TV ? "tv" : "phone"} />
        </View>
      ) : null}
      {inRoom && room.snapshot && IS_TV && controlsVisible && roomCtx.actions ? (
        <View style={styles.roomChatTv} pointerEvents="box-none">
          <TVRoomChatStrip chat={roomChat} names={roomNames} onReact={(id) => void roomCtx.actions?.react(id)} />
        </View>
      ) : null}
      {inRoom && !IS_TV && !chatOpen ? (
        <View style={styles.roomBurst} pointerEvents="none">
          <ReactionBurst chat={roomChat} names={roomNames} />
        </View>
      ) : null}
      {controlsVisible && IS_TV && TVPlayerControls ? (
        <TVPlayerControls
          title={stream.title ?? "Now playing"}
          paused={paused}
          position={position}
          duration={duration}
          summary={trackSummary(tvPanelState)}
          skip={skip ? { label: skip.label, onPress: () => runSkip(skip.action) } : null}
          returnFocusTo={returnFocusTo}
          onTogglePause={room.mode === "room_readonly" ? null : () => { userTogglePause(); scheduleHide(); }}
          onOpenPanel={openTvPanel}
          onSeekZoneChange={(inZone) => {
            seekZoneRef.current = inZone;
          }}
          onActivity={scheduleHide}
        />
      ) : controlsVisible ? (
        <View style={styles.overlay} pointerEvents="box-none">
          <View style={styles.topBar}>
            <IconButton icon={ChevronDown} onPress={onClose} accessibilityLabel="Close player" color="#fff" />
            <Text style={styles.title} numberOfLines={1}>
              {stream.title ?? "Now playing"}
            </Text>
            {inRoom ? null : <CastButton tintColor="#fff" />}
            {inRoom ? (
              <IconButton icon={MessageCircle} onPress={() => setChatOpen(true)} accessibilityLabel="Chat" color="#fff" />
            ) : null}
            <IconButton
              icon={SlidersHorizontal}
              onPress={() => setPickerOpen(true)}
              accessibilityLabel="Audio, subtitles and quality"
              color="#fff"
            />
          </View>
          {room.mode === "room_readonly" ? null : (
          <View style={styles.centerRow}>
            <Pressable
              onPress={() => {
                userSeek(positionRef.current - 10);
                scheduleHide();
              }}
              accessibilityRole="button"
              accessibilityLabel="Back 10 seconds"
              style={styles.jump}
            >
              <Icon icon={SkipBack} size={30} color="#fff" fill />
              <Text style={styles.jumpTxt}>10</Text>
            </Pressable>
            <IconButton
              icon={paused ? Play : Pause}
              onPress={() => {
                if (castingRef.current) {
                  void (pausedRef.current ? receiver.play() : receiver.pause()).catch(() => undefined);
                }
                userTogglePause();
                scheduleHide();
              }}
              accessibilityLabel={paused ? "Play" : "Pause"}
              color="#fff"
              size={56}
              fill
              hasTVPreferredFocus={IS_TV}
            />
            <Pressable
              onPress={() => {
                userSeek(positionRef.current + 30);
                scheduleHide();
              }}
              accessibilityRole="button"
              accessibilityLabel="Forward 30 seconds"
              style={styles.jump}
            >
              <Icon icon={SkipForward} size={30} color="#fff" fill />
              <Text style={styles.jumpTxt}>30</Text>
            </Pressable>
          </View>
          )}
          <View style={styles.bottomBar}>
            {/* Without control no seek control is rendered at all (spec 3.7); the times stay. */}
            {room.mode === "room_readonly" ? null : (
              <Scrubber
                position={position}
                duration={duration}
                onSeek={(sec) => {
                  userSeek(sec);
                  scheduleHide();
                }}
              />
            )}
            <View style={styles.timeRow}>
              <Text style={styles.time} accessibilityLabel={`Elapsed ${formatClock(position)}`}>
                {formatClock(position)}
              </Text>
              <Text style={styles.time} accessibilityLabel={`Remaining ${formatClock(duration - position)}`}>
                -{formatClock(Math.max(0, duration - position))}
              </Text>
            </View>
          </View>
        </View>
      ) : null}

      {!IS_TV && skip ? (
        <Pressable
          onPress={() => runSkip(skip.action)}
          accessibilityRole="button"
          accessibilityLabel={skip.label}
          style={styles.skipBtn}
        >
          <Text style={styles.skipTxt}>{skip.label}</Text>
        </Pressable>
      ) : null}

      {IS_TV && TVUpNextCard && upNextVisible && next ? (
        <TVUpNextCard title={next.title} secondsLeft={upNext.secondsLeft} onPlayNow={advance} onCancel={() => setUpNextDismissed(true)} />
      ) : null}

      {IS_TV && TVOptionsPanel && tvPanel ? (
        <TVOptionsPanel
          title={panelTitle(tvPanel)}
          sections={panelSections(tvPanel, tvPanelState)}
          preferredKey={preferredRowKey(panelSections(tvPanel, tvPanelState))}
          onPick={pickTvOption}
        />
      ) : null}

      {!IS_TV && upNextVisible && next ? (
        <View style={styles.upNext} accessibilityLabel={`Up Next ${next.title}, playing in ${upNext.secondsLeft} seconds`}>
          <Text style={styles.upNextLabel}>UP NEXT</Text>
          <Text style={styles.upNextTitle} numberOfLines={2}>
            {next.title}
          </Text>
          <Text style={styles.upNextCount}>Playing in {upNext.secondsLeft}s</Text>
          <View style={styles.upNextRow}>
            <Pressable onPress={advance} accessibilityRole="button" accessibilityLabel="Play next episode now" style={styles.upNextPlay}>
              <Icon icon={Play} size={16} color={colors.background} fill />
              <Text style={styles.upNextPlayTxt}>Play now</Text>
            </Pressable>
            <Pressable
              onPress={() => setUpNextDismissed(true)}
              accessibilityRole="button"
              accessibilityLabel="Cancel Up Next"
              style={styles.upNextCancel}
            >
              <Text style={styles.upNextCancelTxt}>Cancel</Text>
            </Pressable>
          </View>
        </View>
      ) : null}

      {!IS_TV && inRoom && room.snapshot && roomCtx.actions ? (
        <Modal visible={chatOpen} transparent animationType="slide" onRequestClose={() => setChatOpen(false)}>
          <View style={styles.chatBackdrop}>
            <RoomChatSheet
              chat={roomChat}
              me={room.snapshot.me.user_id}
              error={roomCtx.chatError}
              onSend={(text) => roomCtx.actions!.sendMessage(text)}
              onDelete={(id) => void roomCtx.actions?.deleteMessage(id)}
              onReact={(id) => void roomCtx.actions?.react(id)}
              onClose={() => setChatOpen(false)}
            />
          </View>
        </Modal>
      ) : null}
      <Modal visible={pickerOpen} transparent animationType="slide" onRequestClose={() => setPickerOpen(false)}>
        <View style={styles.sheetBackdrop}>
          <View style={styles.sheet}>
            <View style={styles.sheetHead}>
              <Text style={styles.sheetTitle}>Audio & Subtitles</Text>
              <Pressable
                onPress={() => setPickerOpen(false)}
                accessibilityLabel="Close picker"
                style={styles.closeBtn}
              >
                <Icon icon={ChevronDown} size={22} color={colors.text} />
              </Pressable>
            </View>
            <ScrollView>
              <Text style={styles.sectionLabel}>Quality</Text>
              <View style={styles.chipRow}>
                {QUALITIES.map((q) => (
                  <Pressable
                    key={q}
                    accessibilityRole="button"
                    accessibilityLabel={`Quality ${qualityLabel(q)}`}
                    onPress={() => applyChoices({ quality: q })}
                    style={[styles.chip, quality === q && styles.chipOn]}
                  >
                    <Text style={[styles.chipTxt, quality === q && styles.chipTxtOn]}>{qualityLabel(q)}</Text>
                  </Pressable>
                ))}
              </View>

              <Text style={styles.sectionLabel}>Speed</Text>
              <View style={styles.chipRow}>
                {SPEEDS.map((r) => (
                  <Pressable
                    key={r}
                    accessibilityRole="button"
                    accessibilityLabel={`Speed ${r}x`}
                    onPress={() => setRate(r)}
                    style={[styles.chip, rate === r && styles.chipOn]}
                  >
                    <Text style={[styles.chipTxt, rate === r && styles.chipTxtOn]}>{r}x</Text>
                  </Pressable>
                ))}
              </View>

              <Text style={styles.sectionLabel}>Audio</Text>
              {(streams.data?.audio ?? []).length === 0 ? (
                <Text style={styles.muted}>No selectable audio tracks.</Text>
              ) : (
                (streams.data?.audio ?? []).map((a) => (
                  <Pressable
                    key={a.index}
                    accessibilityRole="button"
                    accessibilityLabel={`Audio ${audioLabel(a)}`}
                    onPress={() => applyChoices({ audioIndex: a.index })}
                    style={[styles.optRow, audioIndex === a.index && styles.optRowOn]}
                  >
                    <Text style={styles.optRowTxt}>{audioLabel(a)}</Text>
                    {audioIndex === a.index ? <Icon icon={Check} size={18} color={colors.accent} /> : null}
                  </Pressable>
                ))
              )}

              <Text style={styles.sectionLabel}>Subtitles</Text>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel="Subtitles off"
                onPress={() => applyChoices({ subtitle: "off" })}
                style={[styles.optRow, subtitle === "off" && styles.optRowOn]}
              >
                <Text style={styles.optRowTxt}>Off</Text>
                {subtitle === "off" ? <Icon icon={Check} size={18} color={colors.accent} /> : null}
              </Pressable>
              {(streams.data?.subtitles ?? []).map((s) => (
                <Pressable
                  key={s.index}
                  accessibilityRole="button"
                  accessibilityLabel={`Subtitle ${subtitleLabel(s)}`}
                  onPress={() => applyChoices({ subtitle: s.index })}
                  style={[styles.optRow, subtitle === s.index && styles.optRowOn]}
                >
                  <Text style={styles.optRowTxt}>{subtitleLabel(s)}</Text>
                  {subtitle === s.index ? <Icon icon={Check} size={18} color={colors.accent} /> : null}
                </Pressable>
              ))}
              <Pressable
                accessibilityRole="button"
                accessibilityLabel="Burn in subtitles"
                onPress={() => applyChoices({ subtitle: "burn" })}
                style={[styles.optRow, subtitle === "burn" && styles.optRowOn]}
              >
                <Text style={styles.optRowTxt}>Burn in (image subs)</Text>
                {subtitle === "burn" ? <Icon icon={Check} size={18} color={colors.accent} /> : null}
              </Pressable>
            </ScrollView>
          </View>
        </View>
      </Modal>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  roomStrip: { position: "absolute", left: spacing.md, right: spacing.md, top: 64 },
  roomStripTv: { position: "absolute", left: 48, right: 48, top: 32 },
  roomChatTv: { position: "absolute", right: 48, top: 96, width: 560 },
  roomBurst: { position: "absolute", left: spacing.md, right: spacing.md, bottom: 140 },
  chatBackdrop: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(0,0,0,0.4)" },
  fill: { flex: 1, backgroundColor: "#000" },
  center: { flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: "#000", gap: spacing.md },
  castPanel: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: "#000",
    gap: spacing.sm,
    paddingHorizontal: spacing.lg,
  },
  castLabel: { ...typography.heading, fontFamily: fonts.display, fontSize: 24, color: "#fff", textAlign: "center" },
  castTitle: { color: "#fff", opacity: 0.7, fontSize: 16, textAlign: "center" },
  overlay: { ...StyleSheet.absoluteFillObject, justifyContent: "space-between" },
  topBar: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    padding: spacing.md,
    backgroundColor: "rgba(0,0,0,0.4)",
  },
  centerRow: { flex: 1, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: spacing.xxl },
  jump: { minWidth: MIN_TOUCH, minHeight: MIN_TOUCH, alignItems: "center", justifyContent: "center" },
  jumpTxt: { color: "#fff", fontSize: 11, fontWeight: "700", marginTop: -2 },
  bottomBar: { paddingHorizontal: spacing.lg, paddingBottom: spacing.lg, backgroundColor: "rgba(0,0,0,0.4)" },
  timeRow: { flexDirection: "row", justifyContent: "space-between" },
  time: { color: "#fff", fontFamily: fonts.mono, fontSize: 12 },
  skipBtn: {
    position: "absolute",
    right: spacing.xl,
    bottom: 110,
    minHeight: MIN_TOUCH,
    paddingHorizontal: spacing.lg,
    justifyContent: "center",
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: "rgba(255,255,255,0.8)",
    backgroundColor: "rgba(0,0,0,0.6)",
  },
  skipTxt: { color: "#fff", fontWeight: "700" },
  upNext: {
    position: "absolute",
    right: spacing.xl,
    bottom: 110,
    width: 280,
    padding: spacing.lg,
    borderRadius: radius.md,
    backgroundColor: "rgba(11,6,4,0.92)",
    borderWidth: 1,
    borderColor: colors.line,
    gap: spacing.xs,
  },
  upNextLabel: { color: colors.textMuted, fontFamily: fonts.mono, fontSize: 11, letterSpacing: 1 },
  upNextTitle: { color: colors.text, fontFamily: fonts.uiSemiBold, fontSize: 16 },
  upNextCount: { color: colors.accent, fontFamily: fonts.mono, fontSize: 12 },
  upNextRow: { flexDirection: "row", gap: spacing.sm, marginTop: spacing.sm },
  upNextPlay: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    minHeight: MIN_TOUCH,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.pill,
    backgroundColor: colors.accent,
  },
  upNextPlayTxt: { color: colors.background, fontWeight: "700" },
  upNextCancel: { minHeight: MIN_TOUCH, paddingHorizontal: spacing.lg, justifyContent: "center" },
  upNextCancelTxt: { color: colors.text },
  title: { ...typography.heading, color: "#fff", flex: 1 },
  errText: { ...typography.body, color: "#fff" },
  retry: { backgroundColor: colors.accent, paddingHorizontal: spacing.xl, paddingVertical: spacing.md, borderRadius: 999 },
  retryText: { color: "#1a1206", fontWeight: "700" },
  close: { color: colors.textMuted, marginTop: spacing.md },
  sheetBackdrop: { flex: 1, backgroundColor: colors.overlay, justifyContent: "flex-end" },
  sheet: {
    maxHeight: "70%",
    backgroundColor: colors.bg2,
    borderTopLeftRadius: radius.lg,
    borderTopRightRadius: radius.lg,
    padding: spacing.lg,
  },
  sheetHead: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: spacing.md },
  sheetTitle: { ...typography.heading },
  closeBtn: { minWidth: MIN_TOUCH, minHeight: MIN_TOUCH, alignItems: "center", justifyContent: "center" },
  sectionLabel: { ...typography.label, marginTop: spacing.md, marginBottom: spacing.sm },
  muted: { ...typography.body, color: colors.textMuted },
  chipRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  chip: {
    minHeight: 40,
    paddingHorizontal: spacing.lg,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.line,
    justifyContent: "center",
  },
  chipOn: { backgroundColor: colors.accent, borderColor: colors.accent },
  chipTxt: { color: colors.text, fontWeight: "600" },
  chipTxtOn: { color: colors.background },
  optRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    minHeight: MIN_TOUCH,
    paddingHorizontal: spacing.sm,
    borderRadius: radius.sm,
  },
  optRowOn: { backgroundColor: colors.surfaceAlt },
  optRowTxt: { ...typography.body },
});
