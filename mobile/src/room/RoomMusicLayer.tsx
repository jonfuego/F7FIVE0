// A music room on the phone and the TV, mounted once in the root layout. It starts the room music engine
// (roomMusic.ts) over react-native-track-player while this user is in a room on a track, passes it the
// app's foreground/background changes, and shows the room's bar: the track, Play / Pause / Next for a
// controller, the queue, Leave. On a TV it plays nothing (the member joined with `has_player: false`) and
// shows the now-playing line only. No blurbs (spec 11): labels and errors.
import React, { useEffect, useRef, useState } from "react";
import { AppState, Pressable, StyleSheet, Text, View } from "react-native";
import TrackPlayer, { State } from "react-native-track-player";

import { startStream } from "@/api/media";
import { fetchServerClock } from "@/live/liveChannel";
import { IS_TV } from "@/state/config";
import { useApi } from "@/state/auth";
import { colors, fonts, MIN_TOUCH, radius, spacing } from "@/state/theme";
import { useRoom } from "./RoomContext";
import { RoomQueueSheet } from "./RoomQueueSheet";
import { LABELS, QUEUE_LABELS } from "./roomLabels";
import { RoomMusicEngine, type RoomMusicPlayer, type RoomTrack } from "./roomMusic";
import { estimateOffset, smoothOffset, type OffsetSample } from "./roomSync";
import { canEditQueue, isMusicRoom } from "./roomView";
import { cleanTitle } from "./roomText";

/** react-native-track-player behind the engine's interface. */
export function trackPlayerAdapter(): RoomMusicPlayer {
  const toTrack = (t: RoomTrack) => ({
    id: t.id,
    url: t.url,
    title: t.title,
    artist: t.artist,
    artwork: t.artwork,
    duration: t.durationSec,
  });
  return {
    setQueue: async (tracks) => {
      await TrackPlayer.setQueue(tracks.map(toTrack));
    },
    appendTrack: async (t) => {
      await TrackPlayer.add(toTrack(t));
    },
    removeAfterFirst: async () => {
      const q = await TrackPlayer.getQueue();
      const idx = (await TrackPlayer.getActiveTrackIndex()) ?? 0;
      const drop = q.map((_, i) => i).filter((i) => i !== idx);
      if (drop.length > 0) await TrackPlayer.remove(drop);
    },
    removeFirst: async () => {
      await TrackPlayer.remove([0]);
    },
    play: () => TrackPlayer.play(),
    pause: () => TrackPlayer.pause(),
    seekTo: (sec) => TrackPlayer.seekTo(sec),
    setRate: (r) => TrackPlayer.setRate(r),
    queueIds: async () => (await TrackPlayer.getQueue()).map((t) => String(t.id)),
    activeId: async () => {
      const t = await TrackPlayer.getActiveTrack();
      return t?.id === undefined ? null : String(t.id);
    },
    position: async () => (await TrackPlayer.getProgress()).position,
    state: async () => {
      const s = (await TrackPlayer.getPlaybackState()).state;
      if (s === State.Playing) return "playing";
      if (s === State.Buffering || s === State.Loading) return "buffering";
      if (s === State.Paused || s === State.Ready || s === State.Stopped) return "paused";
      return "idle";
    },
  };
}

export function RoomMusicLayer(): React.ReactElement | null {
  const room = useRoom();
  const api = useApi();
  const snap = room.view.snapshot;
  const music = room.enabled && !!snap && snap.room.state === "open" && isMusicRoom(snap);
  const roomId = music && snap ? snap.room.id : null;
  const engineRef = useRef<RoomMusicEngine | null>(null);
  const latest = useRef(room);
  const offsetRef = useRef<number | null>(null);
  const [sheet, setSheet] = useState(false);

  useEffect(() => {
    latest.current = room;
  });

  useEffect(() => {
    const first = latest.current.view.snapshot;
    if (!roomId || !first) return;
    let alive = true;
    const measure = async () => {
      const samples: OffsetSample[] = [];
      for (let i = 0; i < 3; i += 1) {
        try {
          samples.push(await fetchServerClock(api.baseUrlValue()));
        } catch {
          // a failed sample is just missing
        }
      }
      const best = estimateOffset(samples);
      if (alive && best !== null) offsetRef.current = smoothOffset(offsetRef.current, best);
    };
    void measure();
    const clockTimer = setInterval(() => void measure(), 60_000);
    const engine = new RoomMusicEngine({
      player: trackPlayerAdapter(),
      resolveTrack: async (id) => {
        try {
          const s = await startStream(api, id);
          return {
            id,
            url: s.url,
            title: s.title ?? "",
            artist: s.artist_name ?? undefined,
            artwork: s.art_url ?? undefined,
            durationSec: s.duration_sec ?? undefined,
          };
        } catch {
          return null;
        }
      },
      hasPlayer: !IS_TV,
      serverNow: () => Date.now() + (offsetRef.current ?? 0),
      now: () => Date.now(),
      report: (r) => latest.current.actions?.report(r),
      setTimeout: (fn, ms) => setTimeout(fn, ms),
      clearTimeout: (id) => clearTimeout(id as ReturnType<typeof setTimeout>),
      setInterval: (fn, ms) => setInterval(fn, ms),
      clearInterval: (id) => clearInterval(id as ReturnType<typeof setInterval>),
      clockReady: () => offsetRef.current !== null,
    });
    engineRef.current = engine;
    engine.start(first.state, first.queue ?? []);
    const sub = AppState.addEventListener("change", (next) => engine.appState(next));
    return () => {
      alive = false;
      clearInterval(clockTimer);
      sub.remove();
      engine.stop();
      engineRef.current = null;
    };
  }, [roomId, api]);

  const state = snap?.state ?? null;
  const queue = snap?.queue ?? null;
  useEffect(() => {
    if (state && queue) engineRef.current?.update(state, queue);
  }, [state, queue]);

  if (!music || !snap) return null;
  const actions = room.actions;
  const playing = snap.state.playing && snap.state.hold === null;
  const current = (snap.queue ?? []).find((q) => q.current);
  const title = current?.hidden ? QUEUE_LABELS.hidden : cleanTitle(current?.title ?? snap.room.title);
  return (
    <View style={styles.wrap} pointerEvents="box-none" testID="room-music-bar">
      <View style={styles.bar}>
        <Text style={styles.title} numberOfLines={1}>
          {title}
        </Text>
        {IS_TV ? null : (
          <View style={styles.actions}>
            {snap.me.has_control ? (
              <>
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={playing ? QUEUE_LABELS.pause : QUEUE_LABELS.play}
                  onPress={() => void actions?.command(playing ? "pause" : "play").catch(() => undefined)}
                  style={styles.btn}
                >
                  <Text style={styles.btnTxt}>{playing ? QUEUE_LABELS.pause : QUEUE_LABELS.play}</Text>
                </Pressable>
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={QUEUE_LABELS.next}
                  onPress={() => void actions?.command("next").catch(() => undefined)}
                  style={styles.btn}
                >
                  <Text style={styles.btnTxt}>{QUEUE_LABELS.next}</Text>
                </Pressable>
              </>
            ) : null}
            <Pressable accessibilityRole="button" accessibilityLabel={QUEUE_LABELS.queue} onPress={() => setSheet(true)} style={styles.btn}>
              <Text style={styles.btnTxt}>{QUEUE_LABELS.queue}</Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={LABELS.leave}
              onPress={() => void actions?.leave().catch(() => undefined)}
              style={styles.btn}
            >
              <Text style={styles.btnTxt}>{LABELS.leave}</Text>
            </Pressable>
          </View>
        )}
      </View>
      {IS_TV ? null : (
        <RoomQueueSheet
          visible={sheet}
          queue={snap.queue ?? []}
          editable={canEditQueue(snap)}
          onClose={() => setSheet(false)}
          onRemove={(id) => void actions?.queueRemove(id).catch(() => undefined)}
          onMove={(id, to) => void actions?.queueMove(id, to).catch(() => undefined)}
        />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { position: "absolute", left: 0, right: 0, bottom: 72 },
  bar: {
    marginHorizontal: spacing.sm,
    padding: spacing.sm,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
    gap: spacing.xs,
  },
  title: { color: colors.text, fontFamily: fonts.uiSemiBold },
  actions: { flexDirection: "row", gap: spacing.sm, flexWrap: "wrap" },
  btn: { minHeight: MIN_TOUCH, paddingHorizontal: spacing.md, justifyContent: "center" },
  btnTxt: { color: colors.text, fontFamily: fonts.uiSemiBold },
});
