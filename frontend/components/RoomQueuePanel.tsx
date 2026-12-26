// A music room's queue, as a list. Presentational: the caller hands in the rows and the
// actions. Titles are cleaned again here and rendered as text nodes. Controllers get Move up,
// Move down and Remove per row (the rules are `queueRowActions`); everyone else sees the
// list and nothing to press.

import { ArrowDown, ArrowUp, Music, X } from "lucide-react";
import { Icon } from "@/components/Icon";
import { cleanTitle } from "@/lib/room-text";
import type { QueueItem } from "@/lib/rooms";
import { queueRowActions } from "@/lib/room-view";

export type RoomQueueActions = {
  remove: (itemId: string) => void;
  move: (itemId: string, toIndex: number) => void;
};

export function formatDuration(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${s < 10 ? "0" : ""}${s}`;
}

export function RoomQueuePanel({
  queue,
  editable,
  actions,
}: {
  queue: readonly QueueItem[];
  editable: boolean;
  actions: RoomQueueActions;
}) {
  if (queue.length === 0) return <p className="m-0 text-sm text-ink-3">Queue is empty</p>;
  return (
    <ol className="m-0 flex list-none flex-col gap-1 p-0" data-testid="room-queue">
      {queue.map((q, i) => {
        const can = queueRowActions(queue, i, editable);
        const title = q.hidden ? "Hidden song" : cleanTitle(q.title);
        return (
          <li
            key={q.id}
            data-testid="room-queue-item"
            aria-current={q.current ? "true" : undefined}
            className={`flex items-center gap-2 text-sm ${q.current ? "text-ink" : "text-ink-2"}`}
          >
            {q.current ? <Icon icon={Music} size={14} aria-label="Playing" /> : <span className="w-[14px]" />}
            <span className="min-w-0 flex-1 [overflow-wrap:anywhere]" data-testid="room-queue-title">
              {title}
            </span>
            {q.hidden ? null : <span className="caption text-ink-3">{formatDuration(q.duration_ms)}</span>}
            {can.canMoveUp ? (
              <button type="button" aria-label="Move up" className="px-1" onClick={() => actions.move(q.id, i - 1)}>
                <Icon icon={ArrowUp} size={14} />
              </button>
            ) : null}
            {can.canMoveDown ? (
              <button type="button" aria-label="Move down" className="px-1" onClick={() => actions.move(q.id, i + 1)}>
                <Icon icon={ArrowDown} size={14} />
              </button>
            ) : null}
            {can.canRemove ? (
              <button type="button" aria-label="Remove" className="px-1" onClick={() => actions.remove(q.id)}>
                <Icon icon={X} size={14} />
              </button>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}
