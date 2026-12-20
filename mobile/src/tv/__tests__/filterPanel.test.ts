// The TV library controls: ONE row above the grid (a type selector and a "Filter & sort" button) instead of
// three rows of chips. In Jon's couch test the type, genre and status/sort rows took two thirds of the
// screen and their labels were cut at the left ("SE", "ENRE").
//
// The store is tested as pure data, the TV ChipBar and SortFilterBar are rendered for real (react-native
// mocked down to host elements) to prove they hand their rows to the panel inside a hub and draw chips
// in place without one, and the row's width is checked against the 960 dp canvas.
import { readFileSync } from "fs";
import { join } from "path";
import React from "react";

import { FilterPanelContext } from "../filterPanelContext";
import { activeFilterCount, createPanelStore, filterButtonLabel, type PanelGroup } from "../filterPanelModel";
import { overscanInsets } from "../layout";
import { controlRowWidth, filterButtonWidth } from "../rowFit";
import { TV_CANVAS, TV_CONTROL, TV_WIDTH } from "../tvTheme";

jest.mock("react-native", () => ({
  ScrollView: "ScrollView",
  Text: "Text",
  View: "View",
  StyleSheet: { create: <T,>(s: T) => s, hairlineWidth: 1 },
  Platform: { isTV: true, OS: "android" },
}));
jest.mock("@/tv/TVPressable", () => ({ TVPressable: "TVPressable" }));
jest.mock("../../ui/Icon", () => ({ Icon: "Icon" }));
jest.mock("lucide-react-native", () => ({ ArrowDown: "ArrowDown", ArrowUp: "ArrowUp" }));

// eslint-disable-next-line @typescript-eslint/no-require-imports
const TestRenderer = require("react-test-renderer");
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
beforeAll(() => {
  jest.spyOn(console, "error").mockImplementation(() => undefined);
});

// eslint-disable-next-line @typescript-eslint/no-require-imports
const { ChipBar } = require("../../ui/ChipBar.tv");
// eslint-disable-next-line @typescript-eslint/no-require-imports
const { SortFilterBar } = require("../../ui/SortFilterBar.tv");

const read = (rel: string): string => readFileSync(join(__dirname, "..", "..", "..", rel), "utf8");
const flat = (rel: string): string => read(rel).replace(/\s+/g, " ");

const group = (slot: PanelGroup["slot"], over: Partial<PanelGroup> = {}): PanelGroup => ({
  slot,
  title: slot,
  options: [
    { key: "a", label: "A" },
    { key: "b", label: "B" },
  ],
  value: "a",
  onSelect: () => undefined,
  ...over,
});

describe("the panel store", () => {
  it("lists rows in panel order (genre, status, sort) whatever order they arrive in", () => {
    const s = createPanelStore();
    s.set(group("sort"));
    s.set(group("genre"));
    s.set(group("status"));
    expect(s.groups().map((g) => g.slot)).toEqual(["genre", "status", "sort"]);
  });

  it("keeps the same array, and tells nobody, while nothing visible changes", () => {
    const s = createPanelStore();
    const heard = jest.fn();
    s.set(group("genre"));
    s.subscribe(heard);
    const before = s.groups();
    s.set(group("genre")); // a re-render hands over the same row again
    expect(s.groups()).toBe(before);
    expect(heard).not.toHaveBeenCalled();
    s.set(group("genre", { value: "b" }));
    expect(heard).toHaveBeenCalledTimes(1);
    expect(s.groups()).not.toBe(before);
  });

  it("a row handed over again still routes a pick to the newest handler", () => {
    const s = createPanelStore();
    const first = jest.fn();
    const second = jest.fn();
    s.set(group("genre", { onSelect: first }));
    const row = s.groups()[0];
    s.set(group("genre", { onSelect: second })); // same look, new closure
    row.onSelect("b");
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledWith("b");
  });

  it("clear removes a row, and a row that was never there is not news", () => {
    const s = createPanelStore();
    const heard = jest.fn();
    s.set(group("status"));
    s.subscribe(heard);
    s.clear("genre");
    expect(heard).not.toHaveBeenCalled();
    s.clear("status");
    expect(s.groups()).toEqual([]);
    expect(heard).toHaveBeenCalledTimes(1);
  });

  it("the button says how many filters are on, and sort never counts", () => {
    const off = [group("genre"), group("status"), group("sort", { value: "b" })];
    expect(activeFilterCount(off)).toBe(0);
    expect(filterButtonLabel(off)).toBe("Filter & sort");
    const on = [group("genre", { value: "b" }), group("status", { value: "b" }), group("sort", { value: "b" })];
    expect(activeFilterCount(on)).toBe(2);
    expect(filterButtonLabel(on)).toBe("Filter & sort (2)");
  });
});

describe("the TV rows inside a hub", () => {
  const genres = [
    { key: "__all__", label: "All" },
    { key: "Action", label: "Action" },
    { key: "Drama", label: "Drama" },
  ];
  const sorts = [
    { key: "title", label: "Title", value: () => 1 },
    { key: "year", label: "Year", value: () => 2 },
  ];
  const filters = [
    { key: "unwatched", label: "Unwatched", predicate: () => true },
    { key: "watched", label: "Watched", predicate: () => true },
  ];

  function screen(store: ReturnType<typeof createPanelStore> | null, handlers: Record<string, jest.Mock>) {
    const body = React.createElement(
      React.Fragment,
      null,
      React.createElement(ChipBar, { label: "Genre", options: genres, value: "Action", onChange: handlers.genre }),
      React.createElement(SortFilterBar, {
        sorts,
        filters,
        filterLabel: "Status",
        sortKey: "title",
        dir: "asc",
        filterKey: null,
        onSortKey: handlers.sort,
        onToggleDir: handlers.dir,
        onFilterKey: handlers.status,
      }),
    );
    return React.createElement(FilterPanelContext.Provider, { value: store }, body);
  }

  const count = (tree: { findAllByType: (t: string) => unknown[] }, type: string): number => tree.findAllByType(type).length;

  it("hands genre, status and sort to the panel and draws nothing itself", () => {
    const store = createPanelStore();
    const h = { genre: jest.fn(), sort: jest.fn(), dir: jest.fn(), status: jest.fn() };
    let r: { root: { findAllByType: (t: string) => unknown[] } };
    TestRenderer.act(() => {
      r = TestRenderer.create(screen(store, h));
    });
    expect(count(r!.root, "TVPressable")).toBe(0);
    expect(count(r!.root, "ScrollView")).toBe(0);
    const [g, st, so] = store.groups();
    expect([g.slot, g.title, g.value]).toEqual(["genre", "Genre", "Action"]);
    expect(g.options.map((o) => o.label)).toEqual(["All", "Action", "Drama"]);
    expect([st.slot, st.title, st.value]).toEqual(["status", "Status", "all"]);
    expect(st.options.map((o) => o.label)).toEqual(["All", "Unwatched", "Watched"]);
    expect([so.slot, so.title, so.value, so.dir]).toEqual(["sort", "Sort by", "title", "asc"]);
    expect(so.options.map((o) => o.label)).toEqual(["Title", "Year"]);
  });

  it("a pick in the panel reaches the screen's own handlers", () => {
    const store = createPanelStore();
    const h = { genre: jest.fn(), sort: jest.fn(), dir: jest.fn(), status: jest.fn() };
    TestRenderer.act(() => {
      TestRenderer.create(screen(store, h));
    });
    const [g, st, so] = store.groups();
    g.onSelect("Drama");
    expect(h.genre).toHaveBeenCalledWith("Drama");
    st.onSelect("unwatched");
    expect(h.status).toHaveBeenCalledWith("unwatched");
    st.onSelect("all");
    expect(h.status).toHaveBeenLastCalledWith(null);
    so.onSelect("year");
    expect(h.sort).toHaveBeenCalledWith("year");
    so.onToggleDir?.();
    expect(h.dir).toHaveBeenCalledTimes(1);
  });

  it("rows leave the panel when the screen unmounts (the type selector changes sections)", () => {
    const store = createPanelStore();
    const h = { genre: jest.fn(), sort: jest.fn(), dir: jest.fn(), status: jest.fn() };
    let r: { unmount: () => void };
    TestRenderer.act(() => {
      r = TestRenderer.create(screen(store, h));
    });
    expect(store.groups()).toHaveLength(3);
    TestRenderer.act(() => r!.unmount());
    expect(store.groups()).toEqual([]);
  });

  it("with no filters (a screen that has only sort) the status row is not offered", () => {
    const store = createPanelStore();
    TestRenderer.act(() => {
      TestRenderer.create(
        React.createElement(
          FilterPanelContext.Provider,
          { value: store },
          React.createElement(SortFilterBar, { sorts, sortKey: "title", dir: "asc", filterKey: null, onSortKey: jest.fn(), onToggleDir: jest.fn(), onFilterKey: jest.fn() }),
        ),
      );
    });
    expect(store.groups().map((g) => g.slot)).toEqual(["sort"]);
  });

  it("outside a hub the same rows are drawn in place, so no screen loses its controls", () => {
    const h = { genre: jest.fn(), sort: jest.fn(), dir: jest.fn(), status: jest.fn() };
    let r: { root: { findAllByType: (t: string) => unknown[] } };
    TestRenderer.act(() => {
      r = TestRenderer.create(screen(null, h));
    });
    // 3 genre chips + (All + 2 status) + 2 sort + the direction button
    expect(count(r!.root, "TVPressable")).toBe(3 + 3 + 2 + 1);
  });

  it("a row without a label is navigation (the type selector, a show's seasons) and stays on screen", () => {
    const store = createPanelStore();
    let r: { root: { findAllByType: (t: string) => unknown[] } };
    TestRenderer.act(() => {
      r = TestRenderer.create(
        React.createElement(
          FilterPanelContext.Provider,
          { value: store },
          React.createElement(ChipBar, { options: genres, value: "Action", onChange: jest.fn(), divider: false }),
        ),
      );
    });
    expect(count(r!.root, "TVPressable")).toBe(3);
    expect(store.groups()).toEqual([]);
  });
});

describe("one row of controls above the grid", () => {
  const labelsIn = (file: string): string[] => {
    const src = read(file);
    const block = src.slice(src.indexOf("sections={["));
    return [...block.matchAll(/label: "([^"]+)"/g)].map((m) => m[1]);
  };
  const usable = TV_CANVAS.width - overscanInsets(TV_CANVAS.width, TV_CANVAS.height).h * 2;

  it.each([
    ["Movies and Shows", "app/(tabs)/movies/index.tsx", 5],
    ["Music", "app/(tabs)/music/index.tsx", 5],
  ])("the %s type selector and the Filter & sort button fit on one row of the 960 dp screen", (_name, file, n) => {
    const labels = labelsIn(file);
    expect(labels).toHaveLength(n);
    expect(controlRowWidth(labels)).toBeLessThanOrEqual(usable);
  });

  it("the button is drawn with the type selector in one row, and nothing else sits above the grid", () => {
    const hub = flat("src/ui/HubScreen.tv.tsx");
    expect(hub).toContain("<View style={styles.bar}>");
    expect(hub.match(/<ChipBar/g)).toHaveLength(1);
    expect(hub.match(/<FilterSortButton/g)).toHaveLength(1);
    expect(hub).not.toContain('label="Browse"');
    expect(hub.indexOf("<FilterSortButton")).toBeLessThan(hub.indexOf("<TVFocusZone"));
    expect(hub.indexOf("<ChipBar")).toBeLessThan(hub.indexOf("<FilterSortButton"));
    const lib = flat("src/ui/LibraryScreen.tv.tsx");
    expect(lib).toContain("<PageTitle>{title}</PageTitle> <FilterSortButton panel={panel} />");
  });

  it("Back closes the panel before it does anything else", () => {
    const hub = flat("src/ui/HubScreen.tv.tsx");
    expect(hub.indexOf("filterPanelBackLayer(panel)")).toBeGreaterThan(-1);
    expect(hub.indexOf("filterPanelBackLayer(panel)")).toBeLessThan(hub.indexOf('name: "hub-landing"'));
    expect(flat("src/ui/LibraryScreen.tv.tsx")).toContain("useTVBack([filterPanelBackLayer(panel)])");
  });

  it("the panel is a side panel inside the margins, and traps the remote while it is open", () => {
    const src = flat("src/tv/FilterPanel.tsx");
    expect(src).toContain("width: TV_WIDTH.filterPanel");
    expect(src).toContain('trap={["up", "down", "left", "right"]}');
    expect(TV_WIDTH.filterPanel).toBeLessThanOrEqual(usable / 2);
    expect(filterButtonWidth()).toBeLessThanOrEqual(TV_WIDTH.filterPanel);
    expect(TV_CONTROL.chip).toBeLessThanOrEqual(36);
  });

  it("the phone's hub and bars are untouched", () => {
    expect(flat("src/ui/HubScreen.tsx")).toContain('label="Browse"');
    expect(read("src/ui/SortFilterBar.tsx")).not.toMatch(/filterPanel/);
    expect(read("src/ui/ChipBar.tsx")).not.toMatch(/filterPanel/);
    expect(read("src/ui/LibraryScreen.tsx")).not.toMatch(/FilterPanel/);
  });
});
