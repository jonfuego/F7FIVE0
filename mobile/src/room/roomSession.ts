// The app's room state machine, apart from React so jest drives it with a fake client, fake timers
// and injected app-state events (spec Range C acceptance 2). RoomProvider (RoomProvider.tsx) owns one
// for the signed-in user while rooms are enabled; it survives navigation because it lives in the root
// layout.
//
// Foreground / background (spec 3.3 and 9): a backgrounded app only gets slow timers and Android may
// suspend it, so nothing that ran while hidden is trusted. After 30 s in the background the session
// closes its live stream (the server then marks this client `away`, and drops it after 5 min, spec 3.3)
// and says so locally. On return it reopens the stream if it closed it, and always takes a fresh
// snapshot and a fresh invite list.
import type { LiveEvent } from "@/live/liveChannel";
import {
  EMPTY_VIEW,
  reduceEvent,
  withInvites,
  withQueue,
  withSnapshot,
  type CommandType,
  type QueueData,
  type RoomInvite,
  type RoomSnapshot,
  type RoomView,
  type SyncReport,
  type ChatPage,
} from "./rooms";
import { chatErrorLabel, chatWithDeleted, chatWithPage, checkBody, pruneReactions, type ChatMessage, type ReactionId } from "./roomChat";

const CHAT_PAGE = 100;
const CHAT_MAX_PAGES = 200;

/** How long in the background before the stream is closed (the server's `away` window). */
export const AWAY_AFTER_MS = 30_000;

export type AppStateName = "active" | "background" | "inactive" | "unknown" | "extension";

/** What the session needs from the room client (roomClient.ts). */
export interface SessionClient {
  clientId: string;
  connect(): void;
  close(): void;
  send(roomId: string, type: CommandType, posMs?: number): Promise<RoomSnapshot>;
  report(roomId: string, r: Omit<SyncReport, "client_id">): Promise<void>;
  rooms: {
    current(): Promise<RoomSnapshot | null>;
    snapshot(id: string): Promise<RoomSnapshot>;
    invites(): Promise<{ count: number; items: RoomInvite[] }>;
    create(mediaFileId: string, opts?: { startSec?: number; inviteUserIds?: string[] }): Promise<RoomSnapshot>;
    join(id: string): Promise<RoomSnapshot>;
    decline(id: string): Promise<void>;
    leave(id: string): Promise<void>;
    messages(id: string, afterSeq?: number, limit?: number): Promise<ChatPage>;
    sendMessage(id: string, body: string): Promise<ChatMessage>;
    deleteMessage(id: string, messageId: string): Promise<void>;
    react(id: string, emojiId: ReactionId): Promise<void>;
    queueAdd(id: string, mediaFileIds: string[]): Promise<QueueData>;
    queueRemove(id: string, itemId: string): Promise<QueueData>;
    queueMove(id: string, itemId: string, toIndex: number): Promise<QueueData>;
  };
}

export type RoomSessionState = {
  view: RoomView;
  /** The stream was closed after 30 s in the background; this client is away. */
  away: boolean;
  /** The live stream is wanted (started, not closed for the background). */
  live: boolean;
  /** The last chat send or delete error, as a short label. */
  chatError: string | null;
};

export type RoomSessionDeps = {
  client: SessionClient;
  setTimeout: (fn: () => void, ms: number) => unknown;
  clearTimeout: (id: unknown) => void;
  onChange?: (state: RoomSessionState) => void;
  /** Wall clock for reactions (how long one stays on screen). */
  now?: () => number;
};

/** A snapshot read that answers 403 or 404: the room ended or this user is no longer in it. */
function isGone(e: unknown): boolean {
  const status = (e as { status?: unknown } | null)?.status;
  return status === 403 || status === 404;
}

export class RoomSession {
  private readonly d: RoomSessionDeps;
  private st: RoomSessionState = { view: EMPTY_VIEW, away: false, live: false, chatError: null };
  private started = false;
  private awayTimer: unknown = null;
  /** Bumped by every snapshot request, so an older answer never replaces a newer one. */
  private snapSeq = 0;

  constructor(deps: RoomSessionDeps) {
    this.d = deps;
  }

  get state(): RoomSessionState {
    return this.st;
  }

  get clientId(): string {
    return this.d.client.clientId;
  }

  private set(next: Partial<RoomSessionState>): void {
    this.st = { ...this.st, ...next };
    this.d.onChange?.(this.st);
  }

  start(): void {
    if (this.started) return;
    this.started = true;
    this.d.client.connect();
    this.set({ live: true, away: false });
    void this.refreshSnapshot();
    void this.refreshInvites();
  }

  stop(): void {
    if (!this.started) return;
    this.started = false;
    this.clearAwayTimer();
    this.d.client.close();
    this.snapSeq += 1;
    this.set({ view: EMPTY_VIEW, live: false, away: false, chatError: null });
  }

  /** One live event (RoomProvider passes every event from the client). */
  handleEvent(ev: Pick<LiveEvent, "type" | "data">): void {
    if (!this.started) return;
    const { view, effect } = reduceEvent(this.st.view, ev, this.now());
    if (view !== this.st.view) this.set({ view });
    // The stream (re)opened: anything may have changed while it was down.
    if (ev.type === "hub.hello") void this.refreshInvites();
    if (effect === "snapshot") void this.refreshSnapshot();
    else if (effect === "invites") void this.refreshInvites();
    else if (effect === "chat") void this.fetchChat();
  }

  private now(): number {
    return this.d.now ? this.d.now() : Date.now();
  }

  private chatFetching = false;
  private chatAgain = false;
  // Counts the snapshots that replaced the chat window. A page requested under an
  // older count is from before that snapshot and is dropped (Range D NIT).
  private chatGen = 0;

  /** Gap recovery: pages of 100 after the contiguous cursor, one drain at a time. A
   * request that arrives while one runs only asks it to go round again; the cursor never
   * moves past a hole and a failed page is retried from where it stopped. */
  async fetchChat(): Promise<void> {
    if (this.chatFetching) {
      this.chatAgain = true;
      return;
    }
    this.chatFetching = true;
    try {
      do {
        this.chatAgain = false;
        const id = this.st.view.snapshot?.room.id;
        if (!id) return;
        for (let i = 0; i < CHAT_MAX_PAGES; i++) {
          const cursor = this.st.view.chat.lastSeq;
          const gen = this.chatGen;
          const page = await this.d.client.rooms.messages(id, cursor, CHAT_PAGE);
          if (!this.started || this.st.view.snapshot?.room.id !== id) return;
          if (gen !== this.chatGen) break;           // a snapshot landed meanwhile: this reply is older than it
          this.set({ view: { ...this.st.view, chat: chatWithPage(this.st.view.chat, id, page) } });
          const now = this.st.view.chat.lastSeq;
          if (page.items.length < CHAT_PAGE || now <= cursor || now >= page.last_seq) break;
        }
      } while (this.chatAgain);
    } catch {
      // the cursor stayed where the last page ended; the next event or snapshot resumes there
    } finally {
      this.chatFetching = false;
    }
  }

  /** Send one message; checked here first, so an empty or too-long one never leaves the app. */
  async sendMessage(text: string): Promise<boolean> {
    const id = this.st.view.snapshot?.room.id;
    if (!id) return false;
    const check = checkBody(text);
    if (!check.ok) {
      this.set({ chatError: chatErrorLabel(check.code) });
      return false;
    }
    try {
      const msg = await this.d.client.rooms.sendMessage(id, check.body);
      this.set({
        view: { ...this.st.view, chat: chatWithPage(this.st.view.chat, id, { items: [msg], last_seq: msg.seq }) },
        chatError: null,
      });
      if (this.st.view.chat.lastSeq < msg.seq) void this.fetchChat();   // the reply sits past a hole
      return true;
    } catch (e) {
      this.set({ chatError: chatErrorLabel(errDetail(e), (e as { status?: number } | null)?.status) });
      return false;
    }
  }

  async deleteMessage(messageId: string): Promise<void> {
    const id = this.st.view.snapshot?.room.id;
    if (!id) return;
    try {
      await this.d.client.rooms.deleteMessage(id, messageId);
      this.set({ view: { ...this.st.view, chat: chatWithDeleted(this.st.view.chat, messageId) } });
    } catch (e) {
      this.set({ chatError: chatErrorLabel(errDetail(e), (e as { status?: number } | null)?.status) });
    }
  }

  /** A reaction. A failure (a rate limit) is dropped: a reaction is a moment. */
  async react(emojiId: ReactionId): Promise<void> {
    const id = this.st.view.snapshot?.room.id;
    if (!id) return;
    try {
      await this.d.client.rooms.react(id, emojiId);
    } catch {
      // see above
    }
  }

  /** Drop reactions that have been on screen long enough (the player calls this on a timer). */
  pruneReactions(): void {
    const chat = pruneReactions(this.st.view.chat, this.now());
    if (chat !== this.st.view.chat) this.set({ view: { ...this.st.view, chat } });
  }

  /** React Native AppState changes. */
  appState(next: AppStateName): void {
    if (!this.started) return;
    if (next === "active") {
      this.clearAwayTimer();
      if (!this.st.live) {
        this.d.client.connect();
        this.set({ live: true, away: false });
      } else if (this.st.away) {
        this.set({ away: false });
      }
      void this.refreshSnapshot();
      void this.refreshInvites();
    } else if (next === "background") {
      if (this.awayTimer !== null || !this.st.live) return;
      this.awayTimer = this.d.setTimeout(() => {
        this.awayTimer = null;
        this.d.client.close();
        this.set({ live: false, away: true });
      }, AWAY_AFTER_MS);
    }
  }

  private clearAwayTimer(): void {
    if (this.awayTimer !== null) this.d.clearTimeout(this.awayTimer);
    this.awayTimer = null;
  }

  /** The room this user is in, fresh from the server (`GET /{id}`, or `/current` when none is known). */
  async refreshSnapshot(): Promise<void> {
    const seq = ++this.snapSeq;
    const known = this.st.view.snapshot?.room.id ?? null;
    let snap: RoomSnapshot | null;
    try {
      snap = known ? await this.d.client.rooms.snapshot(known) : await this.d.client.rooms.current();
    } catch (e) {
      if (!isGone(e)) return; // offline: keep what we have, the next event or foreground retries
      snap = null;
    }
    if (seq !== this.snapSeq || !this.started) return;
    const next = snap && snap.room.state === "open" ? snap : null;
    if (next && next.chat) this.chatGen += 1;
    this.set({ view: withSnapshot(this.st.view, next) });
  }

  async refreshInvites(): Promise<void> {
    try {
      const out = await this.d.client.rooms.invites();
      if (!this.started) return;
      this.set({ view: withInvites(this.st.view, out.items) });
    } catch {
      // keep the last list
    }
  }

  private adopt(snap: RoomSnapshot): RoomSnapshot {
    this.snapSeq += 1;
    if (snap.chat) this.chatGen += 1;
    this.set({ view: withSnapshot(this.st.view, snap) });
    return snap;
  }

  async create(mediaFileId: string, opts?: { startSec?: number; inviteUserIds?: string[] }): Promise<RoomSnapshot> {
    return this.adopt(await this.d.client.rooms.create(mediaFileId, opts));
  }

  async join(roomId: string): Promise<RoomSnapshot> {
    const snap = this.adopt(await this.d.client.rooms.join(roomId));
    if (this.st.view.toast?.room_id === roomId) this.set({ view: { ...this.st.view, toast: null } });
    return snap;
  }

  async decline(roomId: string): Promise<void> {
    await this.d.client.rooms.decline(roomId);
    const v = this.st.view;
    this.set({
      view: {
        ...v,
        invites: v.invites.filter((i) => i.room_id !== roomId),
        toast: v.toast?.room_id === roomId ? null : v.toast,
      },
    });
  }

  async leave(): Promise<void> {
    const id = this.st.view.snapshot?.room.id;
    if (!id) return;
    await this.d.client.rooms.leave(id);
    this.snapSeq += 1;
    this.set({ view: withSnapshot(this.st.view, null) });
  }

  dismissToast(): void {
    if (this.st.view.toast) this.set({ view: { ...this.st.view, toast: null } });
  }

  /** A room command from a controller (play, pause, seek, next). Its reply is the new snapshot. */
  async command(type: CommandType, posMs?: number): Promise<void> {
    const id = this.st.view.snapshot?.room.id;
    if (!id) return;
    const snap = await this.d.client.send(id, type, posMs);
    if (this.st.view.snapshot?.room.id !== id) return;
    // A reply is only newer if its rev is: an event may already have moved past it.
    if (this.st.view.lastRev === null || snap.state.rev > this.st.view.lastRev) this.adopt(snap);
  }

  /** Music rooms: a room on the first track with the rest queued (50 a call). */
  async createMusic(mediaFileIds: string[], opts?: { inviteUserIds?: string[] }): Promise<RoomSnapshot | null> {
    const [first, ...rest] = mediaFileIds;
    if (!first) return null;
    const snap = await this.create(first, opts);
    if (rest.length > 0) await this.queueAdd(rest);
    return snap;
  }

  async queueAdd(mediaFileIds: string[]): Promise<void> {
    const id = this.st.view.snapshot?.room.id;
    if (!id) return;
    for (let i = 0; i < mediaFileIds.length; i += 50) {
      const q = await this.d.client.rooms.queueAdd(id, mediaFileIds.slice(i, i + 50));
      this.applyQueue(id, q);
    }
  }

  async queueRemove(itemId: string): Promise<void> {
    const id = this.st.view.snapshot?.room.id;
    if (id) this.applyQueue(id, await this.d.client.rooms.queueRemove(id, itemId));
  }

  async queueMove(itemId: string, toIndex: number): Promise<void> {
    const id = this.st.view.snapshot?.room.id;
    if (id) this.applyQueue(id, await this.d.client.rooms.queueMove(id, itemId, toIndex));
  }

  private applyQueue(roomId: string, q: QueueData): void {
    if (this.st.view.snapshot?.room.id !== roomId) return;
    this.set({ view: withQueue(this.st.view, q) });
  }

  /** Replace the room after a host action that answers with a snapshot (control, make host, remove). */
  applySnapshot(snap: RoomSnapshot): void {
    if (this.st.view.snapshot?.room.id === snap.room.id) this.adopt(snap);
  }
}

/** The `detail` code from an ApiError body ({"detail": "chat_full"}), if any. */
function errDetail(e: unknown): string | null {
  const body = (e as { body?: unknown } | null)?.body as { detail?: unknown } | undefined;
  return typeof body?.detail === "string" ? body.detail : null;
}
