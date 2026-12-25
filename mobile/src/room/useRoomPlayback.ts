// VideoPlayer's room hook (spec Range C): while this user is in a room playing this title, the player
// follows the room through the parked `videoController` (src/player/playerController.ts): rate nudge,
// seek, and the ready / buffering / catching_up reports, all decided by RoomPlayerSync and roomSync.
// It also measures the server clock (/api/time) and, when the room moves to another title (`next`),
// tells the player to follow.
import { useCallback, useEffect, useRef, useState } from "react";

import { fetchServerClock } from "@/live/liveChannel";
import type { PlayerController } from "@/player/playerController";
import { useApi } from "@/state/auth";
import { useRoom } from "./RoomContext";
import { RoomPlayerSync } from "./roomPlayerSync";
import { estimateOffset, smoothOffset, type OffsetSample } from "./roomSync";
import { transportMode, type TransportMode } from "./roomView";
import type { CommandType, RoomSnapshot } from "./rooms";

const CLOCK_SAMPLES = 3;
const CLOCK_EVERY_MS = 60_000;

export type RoomPlayback = {
  /** In a room that is playing this title. */
  inRoom: boolean;
  /** A room is open for this user, whatever it plays. The player never advances or seeks locally then. */
  bound: boolean;
  /** `local` outside a room; in a room, whether this member may drive the transport. */
  mode: TransportMode;
  snapshot: RoomSnapshot | null;
  /** A room command (controllers only; ignored without control). Seek takes source seconds. */
  command(type: CommandType, posSec?: number): void;
};

export function useRoomPlayback(opts: {
  mediaFileId: string;
  controller: Pick<PlayerController, "play" | "pause" | "setRate" | "getPosition" | "isPaused" | "on">;
  /** Seek to an absolute source second (the player's own seek, which re-bases HLS). */
  seekAbs: (sourceSec: number) => void;
  /** Where the element's clock 0 sits in the source (HLS resume bucket; 0 for direct play). */
  offsetSec: () => number;
  /** Restart the stream at a source second (an HLS target before the encode's start, A2). */
  restartAt?: (sourceSec: number) => void;
  /** The local player is mounted and loaded (not casting, not erroring). */
  ready: boolean;
  /** The room moved to another title: play that one (in the same room). */
  onFollowMedia?: (mediaFileId: string) => void;
}): RoomPlayback {
  const room = useRoom();
  const api = useApi();
  const snapshot = room.view.snapshot;
  const bound = !!snapshot && snapshot.room.state === "open";
  const inRoom = bound && snapshot.state.media_file_id === opts.mediaFileId;
  // A room open on another title is about to move this player there (follow below): until it does,
  // the player is read-only, never local.
  const mode = transportMode(bound ? { hasControl: inRoom && snapshot.me.has_control } : null);

  // ---- server clock ----------------------------------------------------------------------
  const offsetRef = useRef<number | null>(null);
  useEffect(() => {
    if (!inRoom) return;
    let alive = true;
    const measure = async () => {
      const samples: OffsetSample[] = [];
      for (let i = 0; i < CLOCK_SAMPLES; i += 1) {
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
    const timer = setInterval(() => void measure(), CLOCK_EVERY_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [inRoom, api]);

  // ---- the sync loop ---------------------------------------------------------------------
  const optsRef = useRef(opts);
  optsRef.current = opts;
  const actionsRef = useRef(room.actions);
  actionsRef.current = room.actions;
  const syncRef = useRef<RoomPlayerSync | null>(null);
  const appliedRev = useRef<number | null>(null);
  const [active, setActive] = useState(false);
  const roomId = inRoom ? snapshot?.room.id ?? null : null;

  useEffect(() => {
    if (!roomId || !opts.ready) return;
    const startState = room.view.snapshot?.state;
    if (!startState) return;
    const sync = new RoomPlayerSync({
      controller: {
        play: () => optsRef.current.controller.play(),
        pause: () => optsRef.current.controller.pause(),
        seek: (sec) => optsRef.current.seekAbs(sec),
        setRate: (r) => optsRef.current.controller.setRate(r),
        getPosition: () => optsRef.current.controller.getPosition(),
        isPaused: () => optsRef.current.controller.isPaused(),
        on: (e, h) => optsRef.current.controller.on(e, h),
      },
      serverNow: () => Date.now() + (offsetRef.current ?? 0),
      now: () => Date.now(),
      report: (r) => actionsRef.current?.report(r),
      setTimeout: (fn, ms) => setTimeout(fn, ms),
      clearTimeout: (id) => clearTimeout(id as ReturnType<typeof setTimeout>),
      setInterval: (fn, ms) => setInterval(fn, ms),
      clearInterval: (id) => clearInterval(id as ReturnType<typeof setInterval>),
      offsetSec: () => optsRef.current.offsetSec(),
      restartAt: (sec) => optsRef.current.restartAt?.(sec),
      clockReady: () => offsetRef.current !== null,
    });
    syncRef.current = sync;
    appliedRev.current = startState.rev;
    sync.start(startState);
    setActive(true);
    return () => {
      sync.stop();
      syncRef.current = null;
      appliedRev.current = null;
      setActive(false);
    };
    // The loop restarts only for a new room or a reloaded player; state changes go through apply().
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roomId, opts.ready]);

  const state = inRoom ? snapshot?.state ?? null : null;
  useEffect(() => {
    if (!active || !state || !syncRef.current) return;
    if (appliedRev.current === state.rev && state.hold === null) return;
    appliedRev.current = state.rev;
    syncRef.current.apply(state);
  }, [active, state]);

  // ---- the room moved to another title -----------------------------------------------------
  const target = snapshot && snapshot.room.state === "open" ? snapshot.state.media_file_id : null;
  useEffect(() => {
    if (target && target !== opts.mediaFileId) optsRef.current.onFollowMedia?.(target);
  }, [target, opts.mediaFileId]);

  const hasControl = mode === "room_control";
  const command = useCallback(
    (type: CommandType, posSec?: number) => {
      if (!hasControl) return;
      void actionsRef.current?.command(type, posSec === undefined ? undefined : Math.max(0, posSec) * 1000).catch(() => undefined);
    },
    [hasControl],
  );

  return { inRoom, bound, mode, snapshot: inRoom ? snapshot : null, command };
}
