// Media Session for a music room (spec A4.2: "so a background tab keeps playing"). The audio
// elements keep playing in a hidden tab; the session gives the operating system's media
// controls the track's title and, for a controller, play, pause and next as ROOM commands.
// A member without control gets metadata only: the handlers are cleared, so a hardware key
// can not act on the room. `nav` is injected (node:test passes a fake).

export type MediaSessionLike = {
  metadata: unknown;
  playbackState: string;
  setActionHandler(action: string, handler: (() => void) | null): void;
};

export type RoomMediaInfo = {
  title: string | null;
  playing: boolean;
  canControl: boolean;
  play: () => void;
  pause: () => void;
  next: () => void;
};

export const MEDIA_ACTIONS = ["play", "pause", "nexttrack", "previoustrack", "seekto", "seekforward", "seekbackward"] as const;

export function syncMediaSession(
  ms: MediaSessionLike | null | undefined,
  makeMetadata: (title: string) => unknown,
  info: RoomMediaInfo,
): void {
  if (!ms) return;
  if (info.title === null) {
    ms.metadata = null;
    ms.playbackState = "none";
    for (const a of MEDIA_ACTIONS) ms.setActionHandler(a, null);
    return;
  }
  ms.metadata = makeMetadata(info.title);
  ms.playbackState = info.playing ? "playing" : "paused";
  for (const a of MEDIA_ACTIONS) ms.setActionHandler(a, null);
  if (info.canControl) {
    ms.setActionHandler("play", info.play);
    ms.setActionHandler("pause", info.pause);
    ms.setActionHandler("nexttrack", info.next);
  }
}
