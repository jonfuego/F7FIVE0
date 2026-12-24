import fs from "fs";
import path from "path";

// A member who leaves Requests and comes back must see the admin's decision
// without restarting the app (found in the 1.0.27 emulator run).
describe("RequestsScreen refreshes when it regains focus", () => {
  const src = fs.readFileSync(path.join(__dirname, "..", "RequestsScreen.tsx"), "utf8");
  const block = (() => {
    const i = src.indexOf("useFocusEffect(");
    return i < 0 ? "" : src.slice(i, i + 400);
  })();

  it("registers a focus effect", () => {
    expect(src).toMatch(/import \{ useFocusEffect \} from "expo-router"/);
    expect(block).not.toBe("");
  });

  it("refetches my requests and notifications on focus", () => {
    expect(block).toContain("requests.refetch()");
    expect(block).toContain("notifications.refetch()");
  });

  it("refetches the admin queue only for admins", () => {
    expect(block).toMatch(/if \(isAdmin\) void admin\.refetch\(\)/);
  });
});
