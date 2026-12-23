// A focus state that works on the old architecture. See focusTracker.ts for why Pressable's own
// `focused` never turns true there. The TV screens use it through TVPressable; the sign-in screen
// (shared with the phone) uses the hook directly, and on a phone it does nothing and listens to nothing.
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { findNodeHandle, Platform, TVEventHandler, type View } from "react-native";

import { createFocusTracker, type FocusTracker } from "./focusTracker";

let shared: FocusTracker | null = null;

/** The one tracker, fed by the TV event stream the first time anything asks for it. */
export function sharedFocusTracker(): FocusTracker {
  if (!shared) {
    const tracker = createFocusTracker();
    shared = tracker;
    TVEventHandler.addListener((evt) => tracker.handle(evt));
  }
  return shared;
}

export interface TVFocus {
  /** Put on the focusable view (a Pressable's `ref`). */
  ref: RefObject<View | null>;
  /** True while the remote's focus is on this view. */
  focused: boolean;
  /** Put on the same view; they keep the native focus events working where they do fire. */
  onFocus: (e: unknown) => void;
  onBlur: (e: unknown) => void;
}

export function useTVFocus(handlers?: {
  onFocus?: (e: never) => void;
  onBlur?: (e: never) => void;
}): TVFocus {
  const ref = useRef<View | null>(null);
  const [tracked, setTracked] = useState(false);
  const [native, setNative] = useState(false);
  const handlersRef = useRef(handlers);
  handlersRef.current = handlers;

  useEffect(() => {
    // The phone never gets these focus events, and must not start listening for them.
    if (!Platform.isTV) return;
    const node = ref.current;
    const tag = node ? findNodeHandle(node) : null;
    if (tag == null) return;
    const tracker = sharedFocusTracker();
    // A view that took focus as it mounted (hasTVPreferredFocus) was announced before this ran.
    setTracked(tracker.isFocused(tag));
    return tracker.subscribe(tag, setTracked);
  }, []);

  const onFocus = useCallback((e: unknown) => {
    setNative(true);
    (handlersRef.current?.onFocus as ((x: unknown) => void) | undefined)?.(e);
  }, []);
  const onBlur = useCallback((e: unknown) => {
    setNative(false);
    (handlersRef.current?.onBlur as ((x: unknown) => void) | undefined)?.(e);
  }, []);

  return { ref, focused: tracked || native, onFocus, onBlur };
}
