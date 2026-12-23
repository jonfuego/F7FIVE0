import { neighbourNavItem, resolveBack, TV_TABS_BACK_BEHAVIOR, tvNavItems, type BackLayer } from "../backPolicy";

const layer = (name: string, active: boolean, log: string[]): BackLayer => ({
  name,
  active,
  close: () => log.push(name),
});

describe("TV Back: one level up, innermost first", () => {
  it("closes the innermost open layer and nothing else", () => {
    const log: string[] = [];
    const r = resolveBack([layer("panel", true, log), layer("controls", true, log), layer("player", true, log)]);
    expect(r).toEqual({ handled: true, layer: "panel" });
    expect(log).toEqual(["panel"]);
  });

  it("skips layers that are not open", () => {
    const log: string[] = [];
    const r = resolveBack([layer("panel", false, log), layer("controls", true, log)]);
    expect(r).toEqual({ handled: true, layer: "controls" });
    expect(log).toEqual(["controls"]);
  });

  it("with no layer open the key is left to the navigator (which pops one screen)", () => {
    const log: string[] = [];
    const r = resolveBack([layer("panel", false, log), layer("controls", false, log)]);
    expect(r).toEqual({ handled: false });
    expect(log).toEqual([]);
    expect(resolveBack([])).toEqual({ handled: false });
  });

  it("walks out one layer per press: panel, then controls, then the screen", () => {
    const open = { panel: true, controls: true };
    const layers = (): BackLayer[] => [
      { name: "panel", active: open.panel, close: () => (open.panel = false) },
      { name: "controls", active: open.controls, close: () => (open.controls = false) },
    ];
    expect(resolveBack(layers()).layer).toBe("panel");
    expect(resolveBack(layers()).layer).toBe("controls");
    expect(resolveBack(layers()).handled).toBe(false);
  });
});

describe("TV tabs", () => {
  it("steps back through the tabs in the order they were visited", () => {
    expect(TV_TABS_BACK_BEHAVIOR).toBe("history");
  });

  it("builds the bar from the TV tabs only, in bar order", () => {
    const routes = ["index", "music", "movies", "podcasts", "search", "account"];
    expect(tvNavItems(routes)).toEqual([
      { route: "index", label: "Home" },
      { route: "music", label: "Music" },
      { route: "movies", label: "Movies & Shows" },
      { route: "search", label: "Search" },
    ]);
  });

  it("skips a TV tab the navigator does not have, and never invents one", () => {
    expect(tvNavItems(["index", "search", "settings"]).map((i) => i.route)).toEqual(["index", "search"]);
  });

  it("the remote stops at both ends of the bar instead of leaving it sideways", () => {
    const items = tvNavItems(["index", "music", "movies", "search"]);
    expect(neighbourNavItem(items, 0, "left")).toBe(0);
    expect(neighbourNavItem(items, 3, "right")).toBe(3);
    expect(neighbourNavItem(items, 1, "right")).toBe(2);
    expect(neighbourNavItem(items, 2, "left")).toBe(1);
  });
});
