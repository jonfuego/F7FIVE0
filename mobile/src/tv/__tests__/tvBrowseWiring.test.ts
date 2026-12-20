// Browsing wiring on the TV build (sources are read; jest runs without a device): Home is rows with a
// details panel, every card opens a TV detail screen whose first button takes the remote, each route
// swaps in its TV screen only in the TV build, and the phone keeps the screens it has.
import { readFileSync } from "fs";
import { join } from "path";

import { tvOr } from "../../screens/tv/tvOr";

const mobile = join(__dirname, "..", "..", "..");
const read = (rel: string): string => readFileSync(join(mobile, rel), "utf8");
const flat = (rel: string): string => read(rel).replace(/\s+/g, " ");

describe("Home on a TV", () => {
  const src = flat("app-tv/browse.tv.tsx");

  it("is rows of large cards under a details panel, built from the tested row data", () => {
    expect(src).toContain("buildRails({");
    expect(src).toContain("<TVInfoPanel store={store} fallbackTitle=\"Home\" />");
    expect(src).toContain("onFocusGain={onFocused}");
    expect(src).toContain("onFocused={() => store.set(itemInfo(item))}");
  });

  it("every card opens its detail screen, and one card starts focused", () => {
    expect(src).toContain("onOpen={() => router.push(item.href)}");
    expect(src).not.toContain("/watch/");
    expect(src).toContain("preferred={focus?.rail === rail.key && focus.index === index}");
    expect(src.match(/hasTVPreferredFocus=\{preferred\}/g) ?? []).toHaveLength(3);
  });

  it("an empty library says so and the Refresh button takes the focus", () => {
    expect(src).toContain('emptyTitle="Your library is empty"');
    expect(flat("src/ui/QueryState.tv.tsx")).toMatch(/<TVPressable onPress=\{onPress\} hasTVPreferredFocus/);
  });
});

describe("TV detail screens", () => {
  const screens: [string, string][] = [
    ["MovieDetail", "movie"],
    ["ShowDetail", "show"],
    ["MusicVideoRelease", "music video release"],
    ["ArtistDetail", "artist"],
  ];

  it.each(screens)("%s (%s): the first button is the primary action and takes the remote", (name) => {
    const src = flat(`src/screens/tv/${name}.tv.tsx`);
    const first = src.indexOf("<TVAction");
    expect(first).toBeGreaterThan(-1);
    expect(src.slice(first, first + 40)).toContain("preferred");
    expect(src.slice(first, first + 80)).toContain("primary");
  });

  it("the movie's first button is Play or Resume with the saved position, and From beginning follows", () => {
    const src = flat("src/screens/tv/MovieDetail.tv.tsx");
    expect(src).toContain("label={playLabel(resumeAt)}");
    expect(src).toContain("router.push(playHref(fileId, resumeAt || undefined))");
    expect(src).toContain("router.push(playHref(fileId, 0))");
    expect(src.indexOf("playLabel(resumeAt)")).toBeLessThan(src.indexOf('label="From beginning"'));
  });

  it("the show's first button resumes the episode in progress", () => {
    const src = flat("src/screens/tv/ShowDetail.tv.tsx");
    expect(src).toContain("showPrimary(onDeckEp, progressMap)");
    expect(src).toContain("label={primary.label}");
  });

  it("music video artists start on the first release", () => {
    expect(read("src/screens/tv/MusicVideoArtist.tv.tsx")).toContain("hasTVPreferredFocus={index === 0}");
  });

  it("the detail layout is one focus zone over a scrolling page", () => {
    const src = flat("src/tv/TVDetail.tsx");
    expect(src).toContain("<TVFocusZone> <ScrollView");
    expect(src).toContain("hasTVPreferredFocus={preferred}");
  });
});

describe("routes take the TV screen only in the TV build", () => {
  const routes: [string, string, string, string][] = [
    ["app/(tabs)/movies/movie/[id].tsx", "MovieDetailScreen", "TvMovieDetail", "MovieDetail"],
    ["app/(tabs)/movies/show/[id].tsx", "ShowDetailScreen", "TvShowDetail", "ShowDetail"],
    ["app/(tabs)/movies/mv-artist/[id].tsx", "MusicVideoArtistScreen", "TvMusicVideoArtist", "MusicVideoArtist"],
    ["app/(tabs)/movies/mv-release/[id].tsx", "MusicVideoReleaseScreen", "TvMusicVideoRelease", "MusicVideoRelease"],
    ["app/(tabs)/music/artist/[id].tsx", "ArtistDetailScreen", "TvArtistDetail", "ArtistDetail"],
  ];

  it.each(routes)("%s keeps its phone screen and exports tvOr(phone, tv)", (file, phone, tv, stub) => {
    const src = flat(file);
    expect(src).toContain(`function ${phone}(): React.ReactElement {`);
    expect(src).not.toContain(`export default function ${phone}`);
    expect(src).toContain(`export default tvOr(${phone}, ${tv});`);
    expect(src).toContain(`import ${tv} from "@/screens/tv/${stub}";`);
  });

  it.each(routes)("%s: the phone stub is null and the TV screen is its own file", (_file, _phone, _tv, stub) => {
    const phoneStub = flat(`src/screens/tv/${stub}.ts`);
    expect(phoneStub).toMatch(/: ComponentType \| null = null;/);
    expect(phoneStub).toContain("export default Tv");
    expect(() => read(`src/screens/tv/${stub}.tv.tsx`)).not.toThrow();
  });

  it("the phone's movie screen still starts on Play with the remote (the check that was already there)", () => {
    expect(flat("app/(tabs)/movies/movie/[id].tsx")).toContain("hasTVPreferredFocus={IS_TV}");
  });

  it("tvOr hands the phone its own screen, and the TV its own when it has one", () => {
    const phone = () => null;
    const tv = () => null;
    expect(tvOr(phone, null)).toBe(phone);
    expect(tvOr(phone, tv)).toBe(tv);
  });
});

describe("the TV library screens", () => {
  it("get their grid, chips and title from TV versions of the shared pieces", () => {
    for (const n of ["ChipBar", "HubScreen", "LibraryScreen", "PageTitle", "RefreshableGrid", "SortFilterBar", "Rail", "PosterCard", "Tile"]) {
      expect(() => read(`src/ui/${n}.tv.tsx`)).not.toThrow();
    }
  });
});
