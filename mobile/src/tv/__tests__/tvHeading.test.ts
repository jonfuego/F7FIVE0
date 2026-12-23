// The heading on a TV library page. Jon's couch test: the "MOVIES" heading was huge and repeated the
// selected tab above it. A hub drops it; a stand-alone page keeps a small one.
import { readFileSync } from "fs";
import { join } from "path";

import { TV_TYPE } from "../tvTheme";

const ui = (name: string): string => readFileSync(join(__dirname, "..", "..", "ui", name), "utf8").replace(/\s+/g, " ");

describe("the hub on a TV", () => {
  const hub = ui("HubScreen.tv.tsx");

  it("draws no page heading over the chips (the selected chip already names the section)", () => {
    expect(hub).not.toContain("<PageTitle>");
    expect(hub).not.toMatch(/import \{ PageTitle \}/);
  });

  it("the phone's hub still draws its title", () => {
    expect(ui("HubScreen.tsx")).toContain("<PageTitle>{current.title}</PageTitle>");
  });
});

describe("the page title on a TV", () => {
  const title = ui("PageTitle.tv.tsx");

  it("is small: heading size, not the display size", () => {
    expect(title).toContain("fontSize: TV_TYPE.heading");
    expect(title).not.toContain("TV_TYPE.display");
    expect(TV_TYPE.heading).toBeLessThanOrEqual(24);
  });

  it("a stand-alone library page keeps it", () => {
    expect(ui("LibraryScreen.tv.tsx")).toContain("<PageTitle>{title}</PageTitle>");
  });
});
