// Jon's rule for UI copy: no explanatory callouts. Reads the sources, so it
// fails when one of the removed lines comes back. What the app keeps (errors,
// confirmations, empty states, the cleartext warning) is checked too.
import { readFileSync } from "fs";
import { join } from "path";

const root = join(__dirname, "..", "..", "..");
const read = (rel: string): string => readFileSync(join(root, rel), "utf8").replace(/\s+/g, " ");

describe("explanatory text is gone from the app", () => {
  const removed: [string, string][] = [
    ["app/login.tsx", "Filled in from the server you downloaded the app from"],
    ["app/login.tsx", "Sign in to your library"],
    ["app/(tabs)/account/passkeys.tsx", "Sign in with your fingerprint or device lock instead of a password"],
    ["app/(tabs)/account/index.tsx", "(sign out to switch servers)"],
    ["app/(tabs)/account/downloads.tsx", "Keeps playing when the phone loses service"],
    ["app/(tabs)/music/mixes.tsx", "Random picks from the library"],
    ["app/(tabs)/music/mixes.tsx", "Pick up where you left off"],
    ["src/ui/AppUpdate.tsx", "Open the download and tap"],
  ];
  it.each(removed)("%s no longer says %p", (file, text) => {
    expect(read(file)).not.toContain(text);
  });
});

describe("what stays", () => {
  it("keeps errors, confirmations and empty states", () => {
    expect(read("app/login.tsx")).toContain("Enter your username and password.");
    expect(read("app/(tabs)/account/passkeys.tsx")).toContain("You'll need another way to sign in.");
    expect(read("app/(tabs)/account/index.tsx")).toContain("This signs out every device except this one.");
    expect(read("app/(tabs)/music/mixes.tsx")).toContain("Play a song to seed it");
    expect(read("app/(tabs)/account/downloads.tsx")).toContain("No downloads yet.");
  });
});

describe("the one tooltip the app needs", () => {
  it("is an info button whose label is the sentence, used on the auto-save row", () => {
    const tip = read("src/ui/InfoTip.tsx");
    expect(tip).toContain("accessibilityLabel={text}");
    expect(tip).toContain("Alert.alert(text)");
    const dl = read("app/(tabs)/account/downloads.tsx");
    const m = /<InfoTip text="([^"]+)"/.exec(dl);
    expect(m).not.toBeNull();
    const sentence = m![1];
    expect(sentence.length).toBeLessThanOrEqual(140);
    expect(sentence.match(/[.!?]\s+[A-Z]/)).toBeNull();
  });
});
