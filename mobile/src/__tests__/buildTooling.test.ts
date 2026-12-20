// Build-tool dependency pins that `expo prebuild` needs. The 1.0.26 audit-gate commit forced
// tar 8.1.10 for the whole tree; @expo/cli 54 declares tar ^7.5.2 and calls extract() the
// tar 7 way, so `expo prebuild` stopped with "TypeError: extract needs input or file".
// `expo export` never calls it, which is why the bundle check passed. These tests keep
// @expo/cli on tar 7 and keep the reviewed build-only exception that goes with it.
import { existsSync, readFileSync } from "fs";
import { join } from "path";

const mobile = join(__dirname, "..", "..");
const pkg = JSON.parse(readFileSync(join(mobile, "package.json"), "utf8"));
const lock = JSON.parse(readFileSync(join(mobile, "package-lock.json"), "utf8"));
const exceptions = JSON.parse(readFileSync(join(mobile, "npm-audit-exceptions.json"), "utf8"));

describe("tar for @expo/cli", () => {
  it("does not force one tar version across the whole tree", () => {
    expect(pkg.overrides.tar).toBeUndefined();
  });

  it("pins tar 7.x under @expo/cli only", () => {
    expect(pkg.overrides["@expo/cli"].tar).toMatch(/^7\.\d+\.\d+$/);
  });

  it("locks every tar copy at 7.x", () => {
    const copies = Object.entries(lock.packages as Record<string, { version: string }>).filter(
      ([name]) => name === "node_modules/tar" || name.endsWith("/node_modules/tar"),
    );
    expect(copies.length).toBeGreaterThan(0);
    for (const [, entry] of copies) expect(entry.version).toMatch(/^7\./);
    expect(lock.packages["node_modules/@expo/cli/node_modules/tar"].version).toBe(pkg.overrides["@expo/cli"].tar);
  });

  it("resolves tar 7 from @expo/cli in the installed tree", () => {
    const cliDir = join(mobile, "node_modules", "@expo", "cli");
    expect(existsSync(cliDir)).toBe(true);
    const resolved = require.resolve("tar/package.json", { paths: [cliDir] });
    expect(JSON.parse(readFileSync(resolved, "utf8")).version).toMatch(/^7\./);
  });

  it("keeps a reviewed build-only exception that names why", () => {
    const entry = exceptions.exceptions.find((e: { package?: string }) => e.package === "tar");
    expect(entry).toBeDefined();
    expect(entry.scope).toBe("build");
    expect(entry.reason).toContain("no fixed 7.x; tar 8 breaks expo prebuild");
    expect(entry.reason).toContain("@expo/cli");
  });
});
