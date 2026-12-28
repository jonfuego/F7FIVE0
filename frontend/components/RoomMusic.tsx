"use client";

// A music room's player, mounted by RoomsLayer while the visitor is in a room on a track. It
// owns the room-driven audio engine (two audio elements, so the next track is buffered and
// starts at the boundary), the transport for controllers (Play, Pause, Next: room commands),
// the queue, the room bar (members, host menu, Leave) and the chat. Without control there is
// no transport and the queue is read-only; Play (local) appears only when the browser refused
// autoplay. Nothing here is a blurb: labels and errors only.

import { useEffect, useRef, useState } from "react";
import { Pause, Play, SkipForward } from "lucide-react";
import { Icon } from "@/components/Icon";
import { RoomBar } from "@/components/RoomBar";
import { RoomChat } from "@/components/RoomChat";
import { RoomPlayPrompt } from "@/components/RoomPlayPrompt";
import { RoomQueuePanel } from "@/components/RoomQueuePanel";
import { createWebRoomAudio } from "@/lib/room-audio-dom";
import type { RoomAudioEngine } from "@/lib/room-audio";
import { syncMediaSession, type MediaSessionLike } from "@/lib/room-media-session";
import { roomStore, useRoomState } from "@/lib/room-store";
import { cleanTitle } from "@/lib/room-text";
import { canEditQueue } from "@/lib/room-view";
import type { QueueItem } from "@/lib/rooms";

export function RoomMusic() {
  const st = useRoomState();
  const snap = st.view.snapshot;
  const roomId = snap?.room.id ?? null;
  const engineRef = useRef<RoomAudioEngine | null>(null);
  const latest = useRef(snap);
  const [blocked, setBlocked] = useState(false);
  const [nowPlaying, setNowPlaying] = useState<QueueItem | null>(null);
  const [chatOpen, setChatOpen] = useState(false);

  useEffect(() => {
    latest.current = snap;
  });

  // One engine per room. The audio of the local dock yields to it.
  useEffect(() => {
    const first = latest.current;
    if (!roomId || !first) return;
    (document.getElementById("mh-dock-audio") as HTMLAudioElement | null)?.pause();
    const { engine, dispose } = createWebRoomAudio({ onBlocked: setBlocked, onNowPlaying: setNowPlaying });
    engineRef.current = engine;
    engine.start(first.state, first.queue ?? []);
    return () => {
      engine.stop();
      dispose();
      engineRef.current = null;
      setBlocked(false);
      setNowPlaying(null);
    };
  }, [roomId]);

  // Every state or queue change goes to the engine.
  const state = snap?.state ?? null;
  const queue = snap?.queue ?? null;
  useEffect(() => {
    if (state && queue) engineRef.current?.update(state, queue);
  }, [state, queue]);

  const canControl = !!snap?.me.has_control;
  const playing = !!state?.playing && state.hold === null;
  useEffect(() => {
    const ms = typeof navigator !== "undefined" && "mediaSession" in navigator ? (navigator.mediaSession as unknown as MediaSessionLike) : null;
    syncMediaSession(
      ms,
      (title) => new MediaMetadata({ title }),
      {
        title: nowPlaying ? cleanTitle(nowPlaying.title) : null,
        playing,
        canControl,
        play: () => void roomStore.command("play"),
        pause: () => void roomStore.command("pause"),
        next: () => void roomStore.command("next"),
      },
    );
  }, [nowPlaying, playing, canControl]);

  if (!snap) return null;
  const editable = canEditQueue(snap);
  return (
    <div
      data-testid="room-music"
      className="fixed bottom-20 right-2 z-40 flex max-h-[70vh] w-[min(28rem,calc(100vw-1rem))] flex-col gap-2 overflow-y-auto border border-line bg-surface-1 p-3 text-ink"
    >
      <RoomPlayPrompt blocked={blocked} onPlay={() => engineRef.current?.playLocal()} />
      <div className="flex items-center gap-2">
        <span className="title-3 min-w-0 flex-1 [overflow-wrap:anywhere]" data-testid="room-music-title">
          {cleanTitle(nowPlaying?.title ?? snap.room.title)}
        </span>
        {canControl ? (
          <span className="flex items-center gap-1" data-testid="room-music-transport">
            <button
              type="button"
              aria-label={playing ? "Pause" : "Play"}
              className="px-2"
              onClick={() => void roomStore.command(playing ? "pause" : "play")}
            >
              <Icon icon={playing ? Pause : Play} size={20} fill />
            </button>
            <button type="button" aria-label="Next" className="px-2" onClick={() => void roomStore.command("next")}>
              <Icon icon={SkipForward} size={20} />
            </button>
          </span>
        ) : null}
      </div>
      <RoomQueuePanel
        queue={snap.queue ?? []}
        editable={editable}
        actions={{
          remove: (id) => void roomStore.queueRemove(id),
          move: (id, to) => void roomStore.queueMove(id, to),
        }}
      />
      <RoomBar
        snapshot={snap}
        error={st.error}
        actions={{
          leave: () => void roomStore.leave(),
          end: () => void roomStore.end(),
          setControl: (id, v) => void roomStore.setControl(id, v),
          setEveryone: (v) => void roomStore.setEveryoneControls(v),
          makeHost: (id) => void roomStore.makeHost(id),
          remove: (id) => void roomStore.remove(id),
        }}
      />
      <RoomChat
        chat={st.view.chat}
        me={snap.me.user_id}
        names={new Map(snap.members.map((m) => [m.id, m.display_name]))}
        error={st.chatError}
        open={chatOpen}
        onToggle={() => setChatOpen((v) => !v)}
        actions={{
          send: (text) => roomStore.sendMessage(text),
          remove: (id) => void roomStore.deleteMessage(id),
          react: (id) => void roomStore.react(id),
        }}
      />
    </div>
  );
}
