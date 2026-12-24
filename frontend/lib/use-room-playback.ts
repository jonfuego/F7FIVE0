// React glue for the watch page: while the page is playing the room's file, a
// RoomPlayerSync drives the <video> from the room state and reports this client's
// sync state. All the rules live in room-player-sync.ts and room-sync.ts; this
// hook only starts, feeds and stops it, and hands back the local Play control's
// state (the browser may refuse play() until the page has had a click).

"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { videoElementController } from "./playerController.ts";
import { roomStore } from "./room-store.ts";
import { RoomPlayerSync } from "./room-player-sync.ts";
import type { RoomSnapshot } from "./rooms.ts";

export function useRoomPlayback(opts: {
  snapshot: RoomSnapshot | null;
  /** The element playing the room's file, and where its clock 0 sits in the source. */
  videoEl: HTMLVideoElement | null;
  offsetSec: number;
  /** The page is playing the room's current file. */
  playingRoomFile: boolean;
  /** Restart the stream at a source second (a room seek to before the encode start). */
  restartAt: (sourceSec: number) => void;
}): { playBlocked: boolean; playLocal: () => void } {
  const { snapshot, videoEl, offsetSec, playingRoomFile, restartAt } = opts;
  const syncRef = useRef<RoomPlayerSync | null>(null);
  const offsetRef = useRef(offsetSec);
  const snapRef = useRef(snapshot);
  const restartRef = useRef(restartAt);
  const lastRev = useRef<number | null>(null);
  const [playBlocked, setPlayBlocked] = useState(false);
  const roomId = snapshot?.room.id ?? null;
  const active = roomId !== null && playingRoomFile && videoEl !== null;

  // Keep the refs current (declared first, so it runs before the effects below).
  useEffect(() => {
    offsetRef.current = offsetSec;
    snapRef.current = snapshot;
    restartRef.current = restartAt;
  });

  useEffect(() => {
    const first = snapRef.current;
    if (!active || !videoEl || !first) return;
    const controller = videoElementController(() => videoEl, () => offsetRef.current);
    const sync = new RoomPlayerSync({
      controller,
      serverNow: () => roomStore.serverNow(),
      now: () => Date.now(),
      report: (r) => void roomStore.report(r),
      setTimeout: (fn, ms) => setTimeout(fn, ms),
      clearTimeout: (id) => clearTimeout(id as ReturnType<typeof setTimeout>),
      setInterval: (fn, ms) => setInterval(fn, ms),
      clearInterval: (id) => clearInterval(id as ReturnType<typeof setInterval>),
      offsetSec: () => offsetRef.current,
      restartAt: (sec) => restartRef.current(sec),
      // Sync starts on a measured clock (the store measures on start and on join).
      clockReady: () => roomStore.getState().offsetMs !== null,
      onPlayBlocked: setPlayBlocked,
    });
    syncRef.current = sync;
    sync.start(first.state);
    lastRev.current = first.state.rev;
    return () => {
      sync.stop();
      controller.dispose();
      syncRef.current = null;
      setPlayBlocked(false);
      // No player any more: out of the wait-set at once.
      void roomStore.report({ state: "ready", has_player: false, pos_ms: 0 });
    };
  }, [active, roomId, videoEl]);

  const rev = snapshot?.state.rev ?? null;
  useEffect(() => {
    const sync = syncRef.current;
    const snap = snapRef.current;
    if (!sync || !snap || rev === null || rev === lastRev.current) return;
    lastRev.current = rev;
    sync.apply(snap.state);
  }, [rev]);

  const playLocal = useCallback(() => syncRef.current?.playLocal(), []);
  return { playBlocked, playLocal };
}
