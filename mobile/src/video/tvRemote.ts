// What a TV remote key does in the video player. The phone player is all touch: a tap
// on the picture shows the controls, and nothing in it listens to a remote, so on a TV
// the Play/Pause key did nothing and the arrow keys could not bring the controls back
// once they had hidden themselves. Pure, so jest covers it without a device.

export type RemoteKey =
  | "up"
  | "down"
  | "left"
  | "right"
  | "select"
  | "playPause"
  | "play"
  | "pause"
  | "fastForward"
  | "rewind"
  | string;

export type RemoteAction = "show" | "togglePause" | "pause" | "resume" | "forward" | "back" | null;

/** The player's response to one remote key. With the controls showing, the arrows and Select
 * belong to focus (move between buttons, press one), so they do nothing here. */
export function remoteAction(key: RemoteKey | undefined, controlsVisible: boolean): RemoteAction {
  switch (key) {
    case "playPause":
      return "togglePause";
    case "play":
      return "resume";
    case "pause":
      return "pause";
    case "fastForward":
      return "forward";
    case "rewind":
      return "back";
    case "up":
    case "down":
    case "left":
    case "right":
    case "select":
      return controlsVisible ? null : "show";
    default:
      return null;
  }
}

/** Seconds a fast-forward or rewind key jumps: the same as the on-screen buttons. */
export const REMOTE_FORWARD_SEC = 30;
export const REMOTE_BACK_SEC = 10;
