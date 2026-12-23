// TV player: after the next episode starts by itself the controls stay hidden until the viewer presses
// a remote key. Pure so jest covers it with Platform.isTV mocked; the phone always shows its controls.
import { Platform } from "react-native";

/** The `auto` route param the TV screen sets when it moves on to the next episode. */
export function isAutoStart(param: string | undefined): boolean {
  return param === "1";
}

/** Whether the controls are up when the player mounts. */
export function initialControlsVisible(autoStarted: boolean): boolean {
  return !(Platform.isTV === true && autoStarted);
}

/** Whether a non-remote trigger (the picture loading, a Skip intro / credits marker) may bring the
 * controls up. After an auto-start only a remote key does, so the next episode begins clean. */
export function controlsMayAutoShow(autoStarted: boolean, remoteTouched: boolean): boolean {
  return !(Platform.isTV === true && autoStarted && !remoteTouched);
}
