// What a TV remote key does in the video player, as a pure function so jest covers it without a device.
//
// Android only sends a key to JS on key-UP (a press is one event), and a press held past 300 ms as
// `longLeft` / `longRight` / ... with eventKeyAction 0 when the hold starts and 1 when it ends, so
// "holding repeats" is a timer the player runs between those two events (a held key never streams
// repeats). A held press does not also send the plain key on release.
//
// The rules (Jon's list):
//   - Centre and Play/Pause toggle pause; Play and Pause set it.
//   - Left / Right seek 10 s, and holding repeats.
//   - Up / Down, or any key, bring the controls back when they are hidden; they hide again by themselves.
//   - While the controls are showing, the arrows belong to focus (Up / Down walk between the seek row
//     and the track buttons), except Left / Right on the seek row, which still seek; Select presses the
//     focused button, so the player does nothing with it.
//   - While an options panel or the Up Next card has focus, every key but Play/Pause belongs to it.
// Back is not a remote key here: it is the Android back button, handled by the Back layers (backLayers).

export type RemoteKey = string;

/** The TV event stream's shape (react-native's HWEvent): the key, and for long presses the phase. */
export interface RemoteEvent {
  eventType?: string;
  /** 0 = key down (a long press starting), 1 = key up (a press, or a long press ending). */
  eventKeyAction?: number;
}

export interface RemoteContext {
  controlsVisible: boolean;
  /** Focus is on the seek row (the play button), where Left / Right seek. */
  seekZone: boolean;
  /** An options panel or the Up Next card is open and owns the keys. */
  focusOwned: boolean;
}

export type RemoteAction =
  | { kind: "show" }
  | { kind: "kick" }
  | { kind: "togglePause" }
  | { kind: "pause" }
  | { kind: "resume" }
  | { kind: "seek"; deltaSec: number }
  | { kind: "seekStart"; deltaSec: number }
  | { kind: "seekStop" };

/** Seconds a Left / Right press seeks, and a held press seeks per repeat. */
export const REMOTE_SEEK_SEC = 10;
/** How often a held Left / Right repeats its seek. */
export const REMOTE_HOLD_INTERVAL_MS = 350;
/** Seconds a fast-forward or rewind media key jumps (a Google TV remote has neither; other remotes do). */
export const REMOTE_FORWARD_SEC = 30;
export const REMOTE_BACK_SEC = 10;

const DIRECTION: Record<string, number> = { left: -1, right: 1, longLeft: -1, longRight: 1 };

/** The player's response to one remote event. An empty list means "not mine, leave it to focus". */
export function remoteActions(evt: RemoteEvent | null | undefined, ctx: RemoteContext): RemoteAction[] {
  const key = evt?.eventType;
  if (!key) return [];
  const isLong = key.startsWith("long");

  // Media keys work whatever has focus.
  switch (key) {
    case "playPause":
      return [{ kind: "togglePause" }, { kind: "show" }];
    case "play":
      return [{ kind: "resume" }, { kind: "kick" }];
    case "pause":
      return [{ kind: "pause" }, { kind: "show" }];
    case "fastForward":
      return [{ kind: "seek", deltaSec: REMOTE_FORWARD_SEC }, { kind: "show" }];
    case "rewind":
      return [{ kind: "seek", deltaSec: -REMOTE_BACK_SEC }, { kind: "show" }];
    default:
      break;
  }

  // A panel or the Up Next card has focus: the arrows and Select are theirs.
  if (ctx.focusOwned) return [];

  // A held key reports twice (start, end). Only a held Left / Right does anything on the end.
  if (isLong && DIRECTION[key] === undefined && evt?.eventKeyAction !== 0) return [];

  const dir = DIRECTION[key];
  if (dir !== undefined) {
    // The end of a hold always stops the repeat, wherever focus has moved to meanwhile.
    if (isLong && evt?.eventKeyAction !== 0) return [{ kind: "seekStop" }, { kind: "kick" }];
    // Controls up: Left / Right seek only from the seek row; elsewhere they move focus between buttons.
    if (ctx.controlsVisible && !ctx.seekZone) return [{ kind: "kick" }];
    if (isLong) return [{ kind: "seekStart", deltaSec: dir * REMOTE_SEEK_SEC }, { kind: "show" }];
    return [{ kind: "seek", deltaSec: dir * REMOTE_SEEK_SEC }, { kind: "show" }];
  }

  switch (key) {
    case "up":
    case "down":
    case "longUp":
    case "longDown":
      return ctx.controlsVisible ? [{ kind: "kick" }] : [{ kind: "show" }];
    case "select":
    case "longSelect":
      // With the controls up, Select belongs to the focused button.
      return ctx.controlsVisible ? [{ kind: "kick" }] : [{ kind: "togglePause" }, { kind: "show" }];
    default:
      // Any other key (menu, info, a number, ...) wakes the controls.
      return key === "blur" || key === "focus" ? [] : ctx.controlsVisible ? [{ kind: "kick" }] : [{ kind: "show" }];
  }
}
