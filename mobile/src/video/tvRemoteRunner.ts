// Carrying out the remote's actions, and the held-key seek repeat, apart from React so jest can drive a
// whole key sequence with fake timers.
import { REMOTE_HOLD_INTERVAL_MS, type RemoteAction, type RoomRemoteCommand } from "./tvRemote";

/** What the player lets the remote do. */
export interface RemoteIO {
  /** Bring the controls up and restart their hide timer. */
  show(): void;
  /** Keep the controls up a while longer (they are already showing). */
  kick(): void;
  togglePause(): void;
  setPaused(paused: boolean): void;
  /** Seek relative to the playhead. */
  seekBy(deltaSec: number): void;
  startHold(deltaSec: number): void;
  stopHold(): void;
  /** In a room: send the command (the player follows the room state that comes back). */
  roomCommand?(command: RoomRemoteCommand): void;
}

export function runRemoteAction(a: RemoteAction, io: RemoteIO): void {
  switch (a.kind) {
    case "show":
      io.show();
      break;
    case "kick":
      io.kick();
      break;
    case "togglePause":
      io.togglePause();
      break;
    case "pause":
      io.setPaused(true);
      break;
    case "resume":
      io.setPaused(false);
      break;
    case "seek":
      io.seekBy(a.deltaSec);
      break;
    case "seekStart":
      io.startHold(a.deltaSec);
      break;
    case "seekStop":
      io.stopHold();
      break;
    case "room":
      io.roomCommand?.(a.command);
      break;
  }
}

export interface HoldSeek {
  /** Seek once now, then again every interval until stop(). A second start replaces the first. */
  start(deltaSec: number): void;
  stop(): void;
  running(): boolean;
}

/** Android sends a held Left / Right as a start and an end, never as repeats, so the player repeats the
 * seek itself between the two. */
export function createHoldSeek(
  seekBy: (deltaSec: number) => void,
  intervalMs: number = REMOTE_HOLD_INTERVAL_MS,
): HoldSeek {
  let timer: ReturnType<typeof setInterval> | null = null;
  const stop = () => {
    if (timer !== null) clearInterval(timer);
    timer = null;
  };
  return {
    start(deltaSec) {
      stop();
      seekBy(deltaSec);
      timer = setInterval(() => seekBy(deltaSec), intervalMs);
    },
    stop,
    running: () => timer !== null,
  };
}
