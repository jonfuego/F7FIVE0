// Does the single control row fit? The hub's one row above the grid is the type selector (a chip per
// section) and the "Filter & sort" button. A pure width estimate from the theme's numbers (text at 0.6 em
// per character, which runs wide) so jest can check it against the 960 dp canvas.
import { FILTER_BUTTON_LABEL } from "./filterPanelModel";
import { TV_CONTROL, TV_TYPE } from "./tvTheme";

/** Horizontal padding of a chip, each side (spacing.md in ChipBar.tv). */
export const CHIP_PAD = 12;
/** Gap between chips (spacing.sm). */
export const CHIP_GAP = 8;
const EM_PER_CHAR = 0.6;

export function chipWidth(label: string): number {
  return CHIP_PAD * 2 + Math.ceil(label.length * TV_TYPE.body * EM_PER_CHAR);
}

/** Width of the type selector: every section's chip and the gaps between them. */
export function typeSelectorWidth(labels: readonly string[]): number {
  return labels.reduce((sum, l) => sum + chipWidth(l), 0) + CHIP_GAP * Math.max(0, labels.length - 1);
}

/** Width of the Filter & sort button at its longest ("Filter & sort (3)": the count of active filters). */
export function filterButtonWidth(): number {
  const longest = `${FILTER_BUTTON_LABEL} (3)`;
  return CHIP_PAD * 2 + TV_CONTROL.navIcon + CHIP_GAP + Math.ceil(longest.length * TV_TYPE.body * EM_PER_CHAR);
}

/** The whole control row: the selector, a 12 dp gap and the button. */
export function controlRowWidth(labels: readonly string[]): number {
  return typeSelectorWidth(labels) + 12 + filterButtonWidth();
}
