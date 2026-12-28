// The chat drawer beside the room bar on the watch page, with the reaction row.
// Presentational: the page hands in the chat view and the actions. Every name and
// body is cleaned again here and rendered as a React text node (bodies keep their
// newlines through `white-space: pre-wrap`). Nothing is ever rendered as HTML or
// turned into a link.

import { useState } from "react";
import {
  BODY_MAX_CHARS,
  cleanBody,
  REACTION_IDS,
  REACTIONS,
  type ChatMessage,
  type ChatReaction,
  type ChatView,
  type ReactionId,
} from "@/lib/room-chat";
import { cleanName } from "@/lib/room-text";

export type RoomChatActions = {
  send: (text: string) => Promise<boolean>;
  remove: (messageId: string) => void;
  react: (emojiId: ReactionId) => void;
};

function MessageRow({ m, mine, onRemove }: { m: ChatMessage; mine: boolean; onRemove: () => void }) {
  return (
    <li className="flex flex-col gap-0.5 text-sm" data-testid="chat-message" data-seq={m.seq}>
      <span className="caption text-ink-3 [overflow-wrap:anywhere]">{cleanName(m.display_name)}</span>
      {m.deleted ? (
        <span className="italic text-ink-3" data-testid="chat-deleted">
          Message deleted
        </span>
      ) : (
        <span className="whitespace-pre-wrap text-ink [overflow-wrap:anywhere]" data-testid="chat-body">
          {cleanBody(m.body)}
        </span>
      )}
      {mine && !m.deleted ? (
        <button type="button" className="self-start text-xs text-ink-3" onClick={onRemove}>
          Delete
        </button>
      ) : null}
    </li>
  );
}

export function ReactionBurst({ reactions, names }: { reactions: readonly ChatReaction[]; names: Map<string, string> }) {
  if (reactions.length === 0) return null;
  return (
    <ul className="m-0 flex list-none flex-wrap gap-2 p-0" aria-live="polite" data-testid="reaction-burst">
      {reactions.map((r) => (
        <li key={r.key} className="text-lg" title={cleanName(names.get(r.user_id))}>
          <span role="img" aria-label={r.emoji_id.replace("_", " ")}>
            {REACTIONS[r.emoji_id]}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function RoomChat({
  chat,
  me,
  names,
  actions,
  error,
  open,
  onToggle,
}: {
  chat: ChatView;
  me: string;
  names: Map<string, string>;
  actions: RoomChatActions;
  error?: string | null;
  open: boolean;
  onToggle: () => void;
}) {
  const [text, setText] = useState("");
  const live = chat.messages.filter((m) => !m.deleted).length;
  return (
    <section aria-label="Chat" data-testid="room-chat" className="flex flex-col gap-2 border-t border-line bg-surface-1 px-4 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="rounded-md border border-line px-3 py-1 text-sm" aria-expanded={open} onClick={onToggle}>
          Chat{live ? ` (${live})` : ""}
        </button>
        <span className="flex flex-wrap gap-1" role="group" aria-label="Reactions">
          {REACTION_IDS.map((id) => (
            <button
              key={id}
              type="button"
              className="rounded-md px-1.5 py-0.5 text-lg"
              aria-label={id.replace("_", " ")}
              onClick={() => actions.react(id)}
            >
              {REACTIONS[id]}
            </button>
          ))}
        </span>
        <ReactionBurst reactions={chat.reactions} names={names} />
      </div>
      {open ? (
        <>
          <ol className="m-0 flex max-h-72 list-none flex-col gap-2 overflow-y-auto p-0" data-testid="chat-list">
            {chat.messages.map((m) => (
              <MessageRow key={m.seq} m={m} mine={m.user_id === me} onRemove={() => actions.remove(m.id)} />
            ))}
          </ol>
          <form
            className="flex items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              void actions.send(text).then((ok) => {
                if (ok) setText("");
              });
            }}
          >
            <textarea
              aria-label="Message"
              rows={2}
              maxLength={BODY_MAX_CHARS * 2}
              value={text}
              className="min-w-0 flex-1 rounded-lg border border-line-strong bg-surface-2 px-2 py-1 text-sm text-ink"
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  e.currentTarget.form?.requestSubmit();
                }
              }}
            />
            <button type="submit" className="rounded-md border border-line px-3 py-1 text-sm">
              Send
            </button>
          </form>
          {error ? (
            <span role="alert" className="text-sm text-danger">
              {error}
            </span>
          ) : null}
        </>
      ) : null}
    </section>
  );
}
