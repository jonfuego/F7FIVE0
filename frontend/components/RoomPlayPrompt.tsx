// The local Play control for a room member whose browser refused play() (autoplay
// policy: a direct load or reload of a room page has no click yet). It is outside
// the room's transport rules on purpose: any member sees it, with or without
// control, and it only starts this element; it never sends a room command.

import { Icon } from "@/components/Icon";
import { Play } from "lucide-react";

export function RoomPlayPrompt({ blocked, onPlay }: { blocked: boolean; onPlay: () => void }) {
  if (!blocked) return null;
  return (
    <div className="absolute inset-0 z-30 grid place-items-center bg-black/40">
      <button
        type="button"
        data-testid="room-play-prompt"
        aria-label="Play"
        onClick={onPlay}
        className="flex items-center gap-2 rounded-md bg-ink px-5 py-3 text-bg"
      >
        <Icon icon={Play} size={24} fill aria-hidden="true" />
        <span>Play</span>
      </button>
    </div>
  );
}
