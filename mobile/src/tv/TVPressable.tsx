// Pressable for the 10-foot UI: draws the shared focus ring from the working focus state
// (useTVFocus) instead of Pressable's own `focused`, which never turns true on the old architecture.
// Use it everywhere a TV screen has something the remote can land on.
import React from "react";
import { Pressable, type PressableProps, type StyleProp, type View, type ViewStyle } from "react-native";

import { tvRing } from "./ring";
import { useTVFocus } from "./useTVFocus";

export interface TVPressableState {
  focused: boolean;
  pressed: boolean;
}

export interface TVPressableProps extends Omit<PressableProps, "style" | "children"> {
  /** Plain style or a function of the focus / press state. */
  style?: StyleProp<ViewStyle> | ((s: TVPressableState) => StyleProp<ViewStyle>);
  /** Extra look while focused, on top of the ring (a lighter fill, say). */
  focusStyle?: StyleProp<ViewStyle>;
  /** False when the child draws its own ring (a poster frame inside a tile). */
  ring?: boolean;
  /** For nextFocusUp / Down / Left / Right on a neighbour, and TVFocusGuideView destinations. */
  viewRef?: React.Ref<View>;
  /** Called each time focus arrives (a poster telling the screen's info panel what it is). */
  onFocusGain?: () => void;
  /** Called with true when focus arrives and false when it leaves. */
  onFocusChange?: (focused: boolean) => void;
  children?: React.ReactNode | ((s: TVPressableState) => React.ReactNode);
}

export function TVPressable({
  style,
  focusStyle,
  ring = true,
  viewRef,
  onFocusGain,
  onFocusChange,
  children,
  onFocus,
  onBlur,
  ...rest
}: TVPressableProps): React.ReactElement {
  const f = useTVFocus({ onFocus: onFocus as never, onBlur: onBlur as never });
  const gainRef = React.useRef(onFocusGain);
  gainRef.current = onFocusGain;
  const changeRef = React.useRef(onFocusChange);
  changeRef.current = onFocusChange;
  const first = React.useRef(true);
  React.useEffect(() => {
    if (f.focused) gainRef.current?.();
    // A view that mounts unfocused is not news; every later change is.
    if (!first.current || f.focused) changeRef.current?.(f.focused);
    first.current = false;
  }, [f.focused]);
  const setRef = React.useCallback(
    (node: View | null) => {
      (f.ref as React.MutableRefObject<View | null>).current = node;
      if (typeof viewRef === "function") viewRef(node);
      else if (viewRef) (viewRef as React.MutableRefObject<View | null>).current = node;
    },
    [f.ref, viewRef],
  );
  return (
    <Pressable
      {...rest}
      ref={setRef}
      onFocus={f.onFocus}
      onBlur={f.onBlur}
      style={({ pressed }) => {
        const s = { focused: f.focused, pressed };
        return [
          typeof style === "function" ? style(s) : style,
          ring ? tvRing(f.focused) : null,
          f.focused ? focusStyle : null,
          pressed ? { opacity: 0.85 } : null,
        ];
      }}
    >
      {typeof children === "function" ? children({ focused: f.focused, pressed: false }) : children}
    </Pressable>
  );
}
