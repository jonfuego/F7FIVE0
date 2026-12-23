// Which native view holds the remote's focus, as a pure tracker.
//
// Why this exists: react-native-tvos only sends a view its own focus event (what a Pressable's
// `focused` style state and `onFocus` ride on) when the Fabric surface id is known. This app runs
// the old architecture (newArchEnabled=false), where that id is always -1, so BaseViewManager drops
// the event and `focused` never turns true: no tile, button or row ever drew its highlight. The
// root view's own focus bookkeeping does work on the old architecture: ReactRootView.requestChildFocus
// emits `{ eventType: "focus" | "blur", tag }` on the TV event stream (TVEventHandler /
// useTVEventHandler). This tracker folds that stream into "is view <tag> focused" so a component can
// draw its own focus state. No React, no native modules: jest covers it without a device.

export type FocusListener = (focused: boolean) => void;

/** The part of a TV remote event the tracker reads. */
export interface FocusStreamEvent {
  eventType?: string;
  tag?: number | null;
}

export interface FocusTracker {
  /** Feed one event from the TV event stream; anything but focus / blur is ignored. */
  handle(evt: FocusStreamEvent | null | undefined): void;
  /** React tag of the focused view, or null while nothing holds focus. */
  current(): number | null;
  isFocused(tag: number): boolean;
  /** Called with true / false when `tag` gains / loses focus. Returns the unsubscribe. */
  subscribe(tag: number, listener: FocusListener): () => void;
}

export function createFocusTracker(): FocusTracker {
  let current: number | null = null;
  const listeners = new Map<number, Set<FocusListener>>();

  const notify = (tag: number | null, focused: boolean): void => {
    if (tag == null) return;
    const set = listeners.get(tag);
    if (!set) return;
    for (const l of [...set]) l(focused);
  };

  return {
    handle(evt) {
      if (!evt || typeof evt.tag !== "number") return;
      const tag = evt.tag;
      if (evt.eventType === "focus") {
        if (current === tag) return;
        const prev = current;
        current = tag;
        notify(prev, false);
        notify(tag, true);
      } else if (evt.eventType === "blur") {
        // A late blur for a view that already lost focus to another one is not news.
        if (current !== tag) return;
        current = null;
        notify(tag, false);
      }
    },
    current: () => current,
    isFocused: (tag) => current === tag,
    subscribe(tag, listener) {
      let set = listeners.get(tag);
      if (!set) {
        set = new Set();
        listeners.set(tag, set);
      }
      set.add(listener);
      return () => {
        const s = listeners.get(tag);
        if (!s) return;
        s.delete(listener);
        if (s.size === 0) listeners.delete(tag);
      };
    },
  };
}
