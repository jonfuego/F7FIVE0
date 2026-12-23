// The Filter & sort panel's data, as a pure store. A library screen (Movies, TV Shows, Albums...) already
// owns its genre chips, its status filter and its sort. On a TV those three rows took two thirds of the
// screen, so the TV versions of ChipBar and SortFilterBar no longer draw them: they hand each row to this
// store, and the hub (or stand-alone library page) shows one "Filter & sort" button that opens a side
// panel built from it. No React and no native modules, so jest covers it.
import type { SortDir } from "@/ui/sortFilter";

/** One row a screen hands over, in the order the panel lists them. */
export type PanelSlot = "genre" | "status" | "sort";
export const PANEL_SLOT_ORDER: readonly PanelSlot[] = ["genre", "status", "sort"];

export interface PanelOption {
  key: string;
  label: string;
}

export interface PanelGroup {
  slot: PanelSlot;
  title: string;
  options: PanelOption[];
  /** The selected option's key. */
  value: string | null;
  onSelect: (key: string) => void;
  /** The sort row also owns the direction. */
  dir?: SortDir;
  onToggleDir?: () => void;
}

export interface PanelStore {
  /** Register or refresh a row. Handlers always call the latest ones; subscribers hear about a change
   * only when what is on screen changes (title, options, selection, direction). */
  set(group: PanelGroup): void;
  clear(slot: PanelSlot): void;
  /** The rows in panel order. The same array until something visible changes. */
  groups(): readonly PanelGroup[];
  subscribe(listener: () => void): () => void;
}

const signature = (g: PanelGroup): string =>
  JSON.stringify([g.slot, g.title, g.options.map((o) => [o.key, o.label]), g.value, g.dir ?? null]);

export function createPanelStore(): PanelStore {
  const latest = new Map<PanelSlot, PanelGroup>();
  const sigs = new Map<PanelSlot, string>();
  const listeners = new Set<() => void>();
  let snapshot: readonly PanelGroup[] = [];

  const rebuild = (): void => {
    snapshot = PANEL_SLOT_ORDER.filter((s) => latest.has(s)).map((s) => {
      const g = latest.get(s) as PanelGroup;
      // Indirection: a handler captured in the snapshot still reaches the screen's newest closure.
      return {
        ...g,
        onSelect: (key: string) => latest.get(s)?.onSelect(key),
        onToggleDir: g.onToggleDir ? () => latest.get(s)?.onToggleDir?.() : undefined,
      };
    });
    for (const l of [...listeners]) l();
  };

  return {
    set(group) {
      latest.set(group.slot, group);
      const sig = signature(group);
      if (sigs.get(group.slot) === sig) return;
      sigs.set(group.slot, sig);
      rebuild();
    },
    clear(slot) {
      if (!latest.delete(slot)) return;
      sigs.delete(slot);
      rebuild();
    },
    groups: () => snapshot,
    subscribe(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

/** Rows whose selection is not their first option (genre "All", status "All"). Sort never counts: it
 * always has a choice. The button shows the number so a filtered grid is never a surprise. */
export function activeFilterCount(groups: readonly PanelGroup[]): number {
  return groups.filter((g) => g.slot !== "sort" && g.options.length > 0 && g.value !== g.options[0].key).length;
}

export const FILTER_BUTTON_LABEL = "Filter & sort";

export function filterButtonLabel(groups: readonly PanelGroup[]): string {
  const n = activeFilterCount(groups);
  return n > 0 ? `${FILTER_BUTTON_LABEL} (${n})` : FILTER_BUTTON_LABEL;
}
