// Register the TV Back rules (backPolicy.resolveBack) for as long as this screen is the focused one.
// A tab that is mounted but not showing must not swallow Back, so this rides expo-router's focus
// effect, not a plain mount effect. TV code only.
import { useFocusEffect } from "expo-router";
import { useCallback, useRef } from "react";
import { BackHandler } from "react-native";

import { resolveBack, type BackLayer } from "./backPolicy";

export function useTVBack(layers: BackLayer[]): void {
  const ref = useRef(layers);
  ref.current = layers;
  useFocusEffect(
    useCallback(() => {
      const sub = BackHandler.addEventListener("hardwareBackPress", () => resolveBack(ref.current).handled);
      return () => sub.remove();
    }, []),
  );
}
