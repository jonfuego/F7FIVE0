// How a TV library row finds the Filter & sort panel: a React context holding the panel's store. The hub
// (or stand-alone library page) provides it; the TV ChipBar (genre) and SortFilterBar (status, sort) read
// it, hand over their rows, and draw nothing in the screen. With no provider (a screen outside a hub) they
// draw their chips in place as before. TV code only.
import React, { useContext, useEffect } from "react";

import type { PanelGroup, PanelSlot, PanelStore } from "./filterPanelModel";

export const FilterPanelContext = React.createContext<PanelStore | null>(null);

export function useFilterPanelStore(): PanelStore | null {
  return useContext(FilterPanelContext);
}

/** Hand `group` to the panel for as long as this component is mounted. `undefined` means "this component
 * is not a panel row" and does nothing. Returns true when a panel took the row (so the caller draws
 * nothing in place). */
export function useFilterPanelSlot(slot: PanelSlot, group: PanelGroup | undefined | null): boolean {
  const store = useContext(FilterPanelContext);
  useEffect(() => {
    if (!store || group === undefined) return;
    if (group === null) store.clear(slot);
    else store.set(group);
  });
  useEffect(() => {
    if (!store) return;
    return () => store.clear(slot);
  }, [store, slot]);
  return store != null && group !== undefined && group !== null;
}
