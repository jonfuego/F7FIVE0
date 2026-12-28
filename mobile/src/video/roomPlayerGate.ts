// What the player's own surfaces (the Up Next card and its countdown, Skip intro, Skip credits) may do
// while a Watch Together room is open (Checker B-1). Spec v2 3.7 and amendment A7: in a room nothing
// advances by itself and there is no Up Next card; without control the player does nothing (the skip
// buttons are not rendered); with control a skip is a room command (`seek`, or `next` onto the next
// episode), never a local seek or a local advance. Outside a room the player is unchanged.
// Pure so jest covers it; VideoPlayer only dispatches the action it gets back.
import type { MediaMarker } from "./transport";

export interface PlayerRoomGate {
  /** A room is open for this user. Its player follows the room whatever file it shows. */
  bound: boolean;
  /** This member may drive the room (and the room is playing this file). */
  hasControl: boolean;
}

export type SkipAction =
  /** Local seek to a source second (outside a room only). */
  | { kind: "seek"; sec: number }
  /** Local Up Next advance to the next episode (outside a room only). */
  | { kind: "advance" }
  /** Room `seek` command (controllers only). */
  | { kind: "roomSeek"; sec: number }
  /** Room `next` command (controllers only, episodes with a next episode). */
  | { kind: "roomNext" };

export interface SkipButton {
  label: "Skip intro" | "Skip credits";
  action: SkipAction;
}

/** The actions that move this player alone. None may be produced while a room is open. */
export function isLocalAction(a: SkipAction): boolean {
  return a.kind === "seek" || a.kind === "advance";
}

/** The Up Next card and its auto-advance countdown: never while a room is open (A7). */
export function upNextAllowed(gate: PlayerRoomGate): boolean {
  return !gate.bound;
}

/** The Skip intro / Skip credits button for the active marker, or null when none is shown. */
export function skipButton(
  marker: MediaMarker | null,
  gate: PlayerRoomGate,
  opts: {
    /** A next episode exists (the room's `next` would land on it). */
    hasNext: boolean;
    /** Outside a room: the screen can play the next episode in place. */
    canAdvanceLocally: boolean;
    /** The Up Next card is on screen (it carries the credits action itself). */
    upNextShowing: boolean;
  },
): SkipButton | null {
  if (!marker) return null;
  if (gate.bound && !gate.hasControl) return null;
  if (marker.kind === "intro") {
    return {
      label: "Skip intro",
      action: gate.bound ? { kind: "roomSeek", sec: marker.end_sec } : { kind: "seek", sec: marker.end_sec },
    };
  }
  if (marker.kind === "credits") {
    if (gate.bound) {
      return { label: "Skip credits", action: opts.hasNext ? { kind: "roomNext" } : { kind: "roomSeek", sec: marker.end_sec } };
    }
    if (opts.upNextShowing) return null;
    return { label: "Skip credits", action: opts.canAdvanceLocally ? { kind: "advance" } : { kind: "seek", sec: marker.end_sec } };
  }
  return null;
}
