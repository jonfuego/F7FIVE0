// Remote navigation wiring on the TV build (the sources are read, since jest runs in Node without a
// device): every TV screen file draws focus through the working focus state, every screen sets where
// the remote starts, the nav bar and Back rules are the tested ones, and the phone's files do not import
// any of it.
import { readdirSync, readFileSync, statSync } from "fs";
import { join, relative } from "path";

const mobile = join(__dirname, "..", "..", "..");
const read = (rel: string): string => readFileSync(join(mobile, rel), "utf8");
const flat = (rel: string): string => read(rel).replace(/\s+/g, " ");

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === "__tests__") continue;
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else out.push(p);
  }
  return out;
}

const tvFiles = [...walk(join(mobile, "src")), ...walk(join(mobile, "app-tv"))]
  .filter((p) => /\.tv\.tsx?$/.test(p) || p.includes("app-tv"))
  .map((p) => relative(mobile, p).replace(/\\/g, "/"));

describe("every TV file draws focus with the working state", () => {
  it("finds the TV files", () => {
    expect(tvFiles.length).toBeGreaterThan(15);
  });

  it("no TV file takes Pressable from react-native (a bare Pressable never lights up on the old architecture)", () => {
    const offenders = tvFiles.filter((f) => {
      const src = read(f);
      const importLines = src.match(/import\s*\{[^}]*\}\s*from\s*"react-native"/g) ?? [];
      return importLines.some((l) => /\bPressable\b/.test(l));
    });
    expect(offenders).toEqual([]);
  });

  it("no TV file reads Pressable's own `focused` state", () => {
    const offenders = tvFiles.filter((f) => /\(\{[^)]*\bfocused\b[^)]*\}\)\s*=>\s*\[/.test(read(f)) && !f.endsWith("TVPressable.tsx"));
    expect(offenders).toEqual([]);
  });

  it("TVPressable draws the ring from the tracked focus state", () => {
    const src = flat("src/tv/TVPressable.tsx");
    expect(src).toContain("useTVFocus(");
    expect(src).toContain("ring ? tvRing(f.focused) : null");
    expect(flat("src/tv/ring.ts")).toContain("scale: focused ? TV_RING.scale : 1");
    expect(flat("src/tv/ring.ts")).toContain('borderColor: focused ? TV_RING.color : "transparent"');
  });
});

describe("the TV build gets TV versions of the shared controls", () => {
  const shared = [
    "Tile",
    "PosterCard",
    "ContinueWatchingCard",
    "IconButton",
    "TrackRow",
    "ChipBar",
    "SortFilterBar",
    "QueryState",
    "MiniPlayer",
    "Rail",
    "HubScreen",
    "AlphaRail",
    "MarqueeHeader",
  ];

  it.each(shared)("%s has a .tv.tsx next to the phone file that Metro picks in the TV build", (name) => {
    expect(() => read(`src/ui/${name}.tv.tsx`)).not.toThrow();
    expect(() => read(`src/ui/${name}.tsx`)).not.toThrow();
  });

  it.each(shared)("the phone's %s does not import anything TV-only", (name) => {
    expect(read(`src/ui/${name}.tsx`)).not.toMatch(/@\/tv\//);
  });

  it("the phone's tab layout, home, search and detail screens do not import the TV kit either", () => {
    for (const f of ["src/screens/TabsLayout.tsx", "src/screens/HomeScreen.tsx", "src/screens/SearchScreen.tsx", "src/screens/CollectionsScreen.tsx"]) {
      expect(read(f)).not.toMatch(/@\/tv\//);
    }
  });

  it("the phone's tile and poster keep their own focus style untouched", () => {
    expect(read("src/ui/Tile.tsx")).toContain("focused && styles.focused");
  });
});

describe("the nav bar and Back", () => {
  it("the TV tab layout is a top nav built from TV_TABS, with history back-behaviour", () => {
    const src = flat("src/screens/TabsLayout.tv.tsx");
    expect(src).toContain("backBehavior={TV_TABS_BACK_BEHAVIOR}");
    expect(src).toContain("tabBar={(props) => <TVNavBar {...props} />}");
    expect(src).toContain('tabBarPosition: "top"');
    expect(src).toContain("isTabVisible(route.name, true)");
    expect(flat("src/tv/TVNavBar.tsx")).toContain("tvNavItems(state.routes.map((r) => r.name))");
  });

  it("the nav bar is one focus zone and keeps Left and Right inside it", () => {
    const src = flat("src/tv/TVNavBar.tsx");
    expect(src).toContain('trap={["left", "right"]}');
    expect(src).toContain("<TVNoFocus> <HiveWordmark");
  });

  it("the hub closes a grid back to its landing view before Back leaves the hub", () => {
    const src = flat("src/ui/HubScreen.tv.tsx");
    expect(src).toContain('name: "hub-landing", active: current.key !== first.key, close: () => onSelect(first.key)');
    expect(src).toContain("preferredKey={current.key}");
  });

  it("Collections opens a collection in place and Back closes it first", () => {
    const src = flat("src/screens/CollectionsScreen.tv.tsx");
    expect(src).toContain('name: "collection", active: open !== null, close: () => setOpen(null)');
    expect(src).not.toContain("/movies/collection/");
  });

  it("Back handlers only listen while their screen is the focused one", () => {
    const src = flat("src/tv/useTVBack.ts");
    expect(src).toContain("useFocusEffect(");
    expect(src).toContain('BackHandler.addEventListener("hardwareBackPress"');
  });
});

describe("where the remote starts on each screen", () => {
  it("Home, Search, album detail and Collections set a preferred focus", () => {
    expect(read("app-tv/browse.tv.tsx")).toContain("hasTVPreferredFocus");
    expect(read("app-tv/search.tv.tsx")).toContain("hasTVPreferredFocus");
    expect(read("app-tv/detail.tv.tsx")).toContain("hasTVPreferredFocus");
    expect(read("src/screens/CollectionsScreen.tv.tsx")).toContain("hasTVPreferredFocus={index === 0}");
  });

  it("the hubs start on the selected chip, and an error or empty screen starts on its Retry / Refresh button", () => {
    expect(flat("src/ui/ChipBar.tv.tsx")).toContain("hasTVPreferredFocus={preferredKey === o.key}");
    expect(flat("src/ui/QueryState.tv.tsx")).toMatch(/<TVPressable onPress=\{onPress\} hasTVPreferredFocus/);
  });

  it("every screen body is a focus zone, so focus returns to the last item and never lands on nothing", () => {
    for (const f of ["app-tv/browse.tv.tsx", "app-tv/search.tv.tsx", "app-tv/detail.tv.tsx", "src/ui/HubScreen.tv.tsx", "src/screens/CollectionsScreen.tv.tsx"]) {
      expect(read(f)).toContain("<TVFocusZone");
    }
    expect(flat("src/tv/TVFocusZone.tsx")).toContain("autoFocus={autoFocus}");
  });

  it("sign-in starts on the username when the server is filled in, and the buttons read the tracked focus", () => {
    const src = flat("app/login.tsx");
    expect(src).toContain('hasTVPreferredFocus={IS_TV && firstField === "username"}');
    expect(src).toContain('hasTVPreferredFocus={IS_TV && firstField === "server"}');
    expect(src).toContain("(focused || signInTv.focused) && styles.focusRing");
    expect(src).toContain("(focused || passkeyTv.focused) && styles.focusRing");
  });
});
