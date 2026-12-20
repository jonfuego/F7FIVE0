// Does the top bar fit? A pure estimate of the nav bar's width so jest can check it against the 960 dp
// canvas: the wordmark on its plate, then one pill per tab (padding, icon, gap and the label's text).
// Text is measured at 0.6 em per character, which runs wide for Archivo SemiBold, so a pass here is a
// pass on the device. The first TV pass drew the bar at twice this size and "Search" ran off the edge.
import { TV_CONTROL, TV_TYPE } from "./tvTheme";

/** Horizontal padding of one nav pill, each side (spacing.md in TVNavBar). */
export const NAV_PILL_PAD = 12;
/** Gap between the icon and the label, and between pills (spacing.sm). */
export const NAV_GAP = 8;
const EM_PER_CHAR = 0.6;
/** The wordmark's plate adds a quarter of its height on each side (logoPlatePadRatio). */
const LOGO_ASPECT = 1476 / 298;
const LOGO_PLATE_RATIO = 0.25;

export function navLabelWidth(label: string): number {
  return Math.ceil(label.length * TV_TYPE.nav * EM_PER_CHAR);
}

export function navPillWidth(label: string): number {
  return NAV_PILL_PAD * 2 + TV_CONTROL.navIcon + NAV_GAP + navLabelWidth(label);
}

export function navLogoWidth(): number {
  const h = TV_CONTROL.logo;
  return Math.ceil(h * LOGO_ASPECT + h * LOGO_PLATE_RATIO * 2);
}

/** Width of the bar's content: the wordmark and every pill, with the gaps between pills. */
export function navBarWidth(labels: readonly string[]): number {
  const pills = labels.reduce((sum, l) => sum + navPillWidth(l), 0);
  return navLogoWidth() + pills + NAV_GAP * Math.max(0, labels.length - 1);
}
