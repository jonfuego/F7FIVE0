// The room store: one per tab. Holds the room snapshot, the invite list, the server
// clock offset, and runs the actions. Live events go through the pure reducer in
// rooms.ts; the store only does what the reducer's `effect` asks (fetch a snapshot
// or the invites). A factory with injected parts so node:test can drive it; the
// tab's instance is `roomStore`.

"use client";

import { useSyncExternalStore } from "react";
import { ApiError, apiDelete, apiGet, apiPatch, apiPost } from "./client-api.ts";
import { fetchServerClock, liveManager, type LiveEvent, type LiveManager } from "./live.ts";
import {
  createRoomsApi,
  EMPTY_VIEW,
  reduceEvent,
  withInvites,
  withQueue,
  withSnapshot,
  type CommandType,
  type RoomView,
  type SyncReport,
} from "./rooms.ts";
import { chatErrorLabel, chatWithDeleted, chatWithPage, checkBody, pruneReactions, type ReactionId } from "./room-chat.ts";
import { estimateOffset, smoothOffset, type OffsetSample } from "./room-sync.ts";

export type RoomStoreState = {
  /** Rooms are on and the store is listening. */
  active: boolean;
  view: RoomView;
  /** Server clock minus local clock, ms; null until measured. */
  offsetMs: number | null;
  /** The last action error, as a short label for the UI. */
  error: string | null;
  /** The last chat send or delete error (shown in the chat drawer). */
  chatError: string | null;
};

const INITIAL: RoomStoreState = { active: false, view: EMPTY_VIEW, offsetMs: null, error: null, chatError: null };

/** Short, honest labels for the errors a person can hit (spec 11). */
export function errorLabel(err: unknown): string {
  const detail = err instanceof ApiError ? err.detail : null;
  switch (detail) {
    case "room_full":
      return "Room is full";
    case "already_in_room":
    case "room_open":
      return "Already in a room";
    case "media_not_found":
    case "kind_not_supported":
    case "room_not_found":
      return "Cannot watch this title";
    case "not_ready":
      return "This title is not ready";
    case "room_ended":
      return "Room ended";
    case "queue_full":
      return "Queue is full";
    case "no_control":
    case "host_only":
      return "You cannot do that";
    case "feature_disabled":
      return "Watch together is off";
    default:
      if (err instanceof ApiError && err.status === 429) return "Too many tries, wait a moment";
      return "Something went wrong";
  }
}

export type RoomStoreDeps = {
  api: ReturnType<typeof createRoomsApi>;
  live: Pick<LiveManager, "subscribe" | "setEnabled" | "clientId">;
  /** One /api/time sample. */
  sampleClock: () => Promise<OffsetSample>;
  now: () => number;
  setInterval: (fn: () => void, ms: number) => unknown;
  clearInterval: (id: unknown) => void;
  /** Called when the page returns to the foreground. Returns the unsubscribe. */
  onForeground: (fn: () => void) => () => void;
};

const OFFSET_RESAMPLE_MS = 30_000;

export function createRoomStore(deps: RoomStoreDeps) {
  let state: RoomStoreState = INITIAL;
  const listeners = new Set<() => void>();
  let unsubLive: (() => void) | null = null;
  let unsubForeground: (() => void) | null = null;
  let timer: unknown = null;
  let reactionTimer: unknown = null;
  let measuring = false;

  function set(patch: Partial<RoomStoreState>): void {
    state = { ...state, ...patch };
    for (const l of [...listeners]) l();
  }
  function setView(view: RoomView): void {
    set({ view });
  }

  async function measureOffset(samples: number): Promise<void> {
    if (measuring) return;
    measuring = true;
    try {
      const got: OffsetSample[] = [];
      for (let i = 0; i < samples; i++) {
        try {
          got.push(await deps.sampleClock());
        } catch {
          /* a failed sample is simply not used */
        }
      }
      const best = estimateOffset(got);
      if (best !== null) set({ offsetMs: smoothOffset(state.offsetMs, best) });
    } finally {
      measuring = false;
    }
  }

  async function refreshInvites(): Promise<void> {
    try {
      const { items } = await deps.api.invites();
      setView(withInvites(state.view, items));
    } catch {
      /* keep what we have; the next hello or foreground refreshes */
    }
  }

  // Counts the snapshots that replaced the chat window (join, create, current, a
  // reconnect). A page requested under an older count is from before that snapshot
  // and is dropped (Range D NIT: a delete lost during an outage must not come back
  // through a slow reply).
  let chatGen = 0;
  function applySnapshot(snap: Parameters<typeof withSnapshot>[1]): void {
    if (snap && snap.chat) chatGen += 1;
    setView(withSnapshot(state.view, snap));
  }

  async function refreshSnapshot(): Promise<void> {
    try {
      applySnapshot(await deps.api.current());
    } catch {
      /* same */
    }
  }

  async function refreshAll(): Promise<void> {
    await Promise.all([refreshSnapshot(), refreshInvites()]);
  }

  // Gap recovery: pages of 100 after the contiguous cursor, one drain at a time. A
  // request that comes in while one runs only asks it to go round again, so the
  // cursor never moves past a hole and a failed page is retried from where it stopped.
  let chatFetching = false;
  let chatAgain = false;
  const CHAT_PAGE = 100;
  const CHAT_MAX_PAGES = 200;
  async function fetchChat(): Promise<void> {
    if (chatFetching) {
      chatAgain = true;
      return;
    }
    chatFetching = true;
    try {
      do {
        chatAgain = false;
        const id = state.view.snapshot?.room.id;
        if (!id) return;
        for (let i = 0; i < CHAT_MAX_PAGES; i++) {
          const cursor = state.view.chat.lastSeq;
          const gen = chatGen;
          const page = await deps.api.messages(id, cursor, CHAT_PAGE);
          if (state.view.snapshot?.room.id !== id) return;
          if (gen !== chatGen) break;                  // a snapshot landed meanwhile: this reply is older than it
          setView({ ...state.view, chat: chatWithPage(state.view.chat, id, page) });
          const now = state.view.chat.lastSeq;
          if (page.items.length < CHAT_PAGE || now <= cursor || now >= page.last_seq) break;
        }
      } while (chatAgain);
    } catch {
      /* the cursor stayed where the last page ended; the next event or snapshot resumes there */
    } finally {
      chatFetching = false;
    }
  }

  function onEvent(ev: LiveEvent): void {
    const { view, effect } = reduceEvent(state.view, ev, deps.now());
    if (view !== state.view) setView(view);
    if (ev.type === "hub.hello") void measureOffset(4);
    if (effect === "snapshot") void refreshAll();
    else if (effect === "invites") void refreshInvites();
    else if (effect === "chat") void fetchChat();
  }

  async function act<T>(fn: () => Promise<T>): Promise<T | null> {
    try {
      const out = await fn();
      if (state.error !== null) set({ error: null });
      return out;
    } catch (err) {
      set({ error: errorLabel(err) });
      return null;
    }
  }

  const roomId = (): string | null => state.view.snapshot?.room.id ?? null;

  return {
    getState: (): RoomStoreState => state,
    subscribe(l: () => void): () => void {
      listeners.add(l);
      return () => {
        listeners.delete(l);
      };
    },
    serverNow: (): number => deps.now() + (state.offsetMs ?? 0),
    clientId: (): string => deps.live.clientId(),

    /** Start listening (rooms are on and the user is signed in). Idempotent. */
    start(): void {
      if (state.active) return;
      set({ active: true });
      deps.live.setEnabled(true);
      unsubLive = deps.live.subscribe(onEvent);
      unsubForeground = deps.onForeground(() => {
        void refreshAll();
        void measureOffset(4);
      });
      timer = deps.setInterval(() => {
        if (state.view.snapshot) void measureOffset(4);
      }, OFFSET_RESAMPLE_MS);
      reactionTimer = deps.setInterval(() => {
        const chat = pruneReactions(state.view.chat, deps.now());
        if (chat !== state.view.chat) setView({ ...state.view, chat });
      }, 1000);
      void measureOffset(5);
      void refreshAll();
    },

    stop(): void {
      if (!state.active) return;
      unsubLive?.();
      unsubForeground?.();
      unsubLive = unsubForeground = null;
      if (timer !== null) deps.clearInterval(timer);
      if (reactionTimer !== null) deps.clearInterval(reactionTimer);
      timer = reactionTimer = null;
      deps.live.setEnabled(false);
      set({ active: false, view: EMPTY_VIEW });
    },

    refreshInvites,
    refreshSnapshot,
    dismissToast: () => setView({ ...state.view, toast: null }),
    clearError: () => set({ error: null }),

    async create(mediaFileId: string, opts: { startSec?: number; inviteUserIds?: string[] } = {}) {
      const snap = await act(() => deps.api.create(mediaFileId, opts));
      if (snap) {
        applySnapshot(snap);
        void measureOffset(5);
      }
      return snap;
    },
    async join(id: string) {
      const snap = await act(() => deps.api.join(id));
      if (snap) {
        applySnapshot(snap);
        void measureOffset(5);
      } else {
        void refreshInvites();
      }
      return snap;
    },
    async decline(id: string) {
      await act(() => deps.api.decline(id));
      void refreshInvites();
    },
    async leave() {
      const id = roomId();
      if (!id) return;
      await act(() => deps.api.leave(id));
      setView(withSnapshot(state.view, null));
    },
    async end() {
      const id = roomId();
      if (!id) return;
      await act(() => deps.api.end(id));
      setView(withSnapshot(state.view, null));
    },
    async invite(userIds: string[]) {
      const id = roomId();
      return id ? act(() => deps.api.invite(id, userIds)) : null;
    },
    async command(type: CommandType, posMs?: number) {
      const id = roomId();
      if (!id) return null;
      const snap = await act(() => deps.api.command(id, type, posMs));
      if (snap) applySnapshot(snap);
      return snap;
    },
    /** Music rooms: a room on the first track with the rest queued (50 a call). */
    async createMusic(mediaFileIds: string[], opts: { inviteUserIds?: string[] } = {}) {
      const [first, ...rest] = mediaFileIds;
      if (!first) return null;
      const snap = await this.create(first, opts);
      if (snap && rest.length > 0) await this.queueAdd(rest);
      return snap;
    },
    async queueAdd(mediaFileIds: string[]) {
      const id = roomId();
      if (!id) return;
      for (let i = 0; i < mediaFileIds.length; i += 50) {
        const q = await act(() => deps.api.queueAdd(id, mediaFileIds.slice(i, i + 50)));
        if (!q) return;
        setView(withQueue(state.view, q));
      }
    },
    async queueRemove(itemId: string) {
      const id = roomId();
      const q = id ? await act(() => deps.api.queueRemove(id, itemId)) : null;
      if (q) setView(withQueue(state.view, q));
    },
    async queueMove(itemId: string, toIndex: number) {
      const id = roomId();
      const q = id ? await act(() => deps.api.queueMove(id, itemId, toIndex)) : null;
      if (q) setView(withQueue(state.view, q));
    },
    async setControl(userId: string, canControl: boolean) {
      const id = roomId();
      const snap = id ? await act(() => deps.api.setControl(id, userId, canControl)) : null;
      if (snap) applySnapshot(snap);
    },
    async setEveryoneControls(value: boolean) {
      const id = roomId();
      const snap = id ? await act(() => deps.api.setEveryoneControls(id, value)) : null;
      if (snap) applySnapshot(snap);
    },
    async makeHost(userId: string) {
      const id = roomId();
      const snap = id ? await act(() => deps.api.makeHost(id, userId)) : null;
      if (snap) applySnapshot(snap);
    },
    async remove(userId: string) {
      const id = roomId();
      const snap = id ? await act(() => deps.api.remove(id, userId)) : null;
      if (snap) applySnapshot(snap);
    },
    /** Send one chat message. Checked here first (same rules as the server) so an
     * empty or too-long message never leaves the tab. */
    async sendMessage(text: string): Promise<boolean> {
      const id = roomId();
      if (!id) return false;
      const check = checkBody(text);
      if (!check.ok) {
        set({ chatError: chatErrorLabel(check.code) });
        return false;
      }
      try {
        const msg = await deps.api.sendMessage(id, check.body);
        setView({ ...state.view, chat: chatWithPage(state.view.chat, id, { items: [msg], last_seq: msg.seq }) });
        set({ chatError: null });
        if (state.view.chat.lastSeq < msg.seq) void fetchChat();     // the reply sits past a hole
        return true;
      } catch (err) {
        const e = err instanceof ApiError ? err : null;
        set({ chatError: chatErrorLabel(e?.detail, e?.status) });
        return false;
      }
    },
    async deleteMessage(messageId: string): Promise<void> {
      const id = roomId();
      if (!id) return;
      try {
        await deps.api.deleteMessage(id, messageId);
        setView({ ...state.view, chat: chatWithDeleted(state.view.chat, messageId) });
      } catch (err) {
        const e = err instanceof ApiError ? err : null;
        set({ chatError: chatErrorLabel(e?.detail, e?.status) });
      }
    },
    /** A reaction. Failures (a rate limit) are dropped: a reaction is a moment. */
    async react(emojiId: ReactionId): Promise<void> {
      const id = roomId();
      if (!id) return;
      try {
        await deps.api.react(id, emojiId);
      } catch {
        /* see above */
      }
    },
    clearChatError: () => set({ chatError: null }),
    fetchChat,

    /** A sync report. Failures are dropped: the next one carries the same truth. */
    async report(r: Omit<SyncReport, "client_id" | "rev">) {
      const id = roomId();
      if (!id) return;
      const rev = state.view.lastRev ?? 0;
      try {
        await deps.api.sync(id, { ...r, client_id: deps.live.clientId(), rev });
      } catch {
        /* see above */
      }
    },
  };
}

export type RoomStore = ReturnType<typeof createRoomStore>;

const http = {
  get: <T,>(path: string) => apiGet<T>(path),
  post: <T,>(path: string, body?: unknown) => apiPost<T>(path, body),
  patch: <T,>(path: string, body?: unknown) => apiPatch<T>(path, body),
  del: <T,>(path: string) => apiDelete<T>(path),
};

export const roomsApi = createRoomsApi(http);

export const roomStore: RoomStore = createRoomStore({
  api: roomsApi,
  live: liveManager,
  sampleClock: fetchServerClock,
  now: () => Date.now(),
  setInterval: (fn, ms) => setInterval(fn, ms),
  clearInterval: (id) => clearInterval(id as ReturnType<typeof setInterval>),
  onForeground: (fn) => {
    if (typeof document === "undefined") return () => {};
    const h = () => {
      if (document.visibilityState === "visible") fn();
    };
    document.addEventListener("visibilitychange", h);
    return () => document.removeEventListener("visibilitychange", h);
  },
});

/** The store's state, re-rendering on every change. */
export function useRoomState(): RoomStoreState {
  return useSyncExternalStore(roomStore.subscribe, roomStore.getState, () => INITIAL);
}
