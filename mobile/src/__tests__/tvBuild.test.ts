// The Google TV build (HQ: tester release, item 6). Reads the build script and the app
// config, so it fails when the TV APK goes back to one ABI, to the wrong file name, or
// loses its launcher banner. The device facts it protects: a Chromecast with Google TV
// runs a 32-bit userspace (armeabi-v7a), so an arm64-only APK is refused with "App not
// installed"; and a TV launcher lists only apps with a leanback entry and a banner.
import { readFileSync } from "fs";
import { join } from "path";

const mobile = join(__dirname, "..", "..");
const script = readFileSync(join(mobile, "..", "scripts", "release-apk.ps1"), "utf8").replace(/\r/g, "");
const config = readFileSync(join(mobile, "app.config.ts"), "utf8");

describe("release 1.0.26 versions and notes", () => {
  it("aligns Android and package versions, the Setup badge and the update notes", () => {
    const pkg = JSON.parse(readFileSync(join(mobile, "package.json"), "utf8"));
    const lock = JSON.parse(readFileSync(join(mobile, "package-lock.json"), "utf8"));
    const readme = readFileSync(join(mobile, "..", "README.md"), "utf8");
    const notes = readFileSync(join(mobile, "..", "release-notes", "1.0.26.md"), "utf8");
    expect(config).toContain('version: "1.0.26"');
    expect(config).toContain("versionCode: 27");
    expect(pkg.version).toBe("1.0.26");
    expect(lock.version).toBe("1.0.26");
    expect(lock.packages[""].version).toBe("1.0.26");
    expect(readme).toContain("F7FIVE0-Setup-1.0.26.exe");
    expect(notes).toMatch(/sign-in[\s\S]*folders[\s\S]*Admin > Scans[\s\S]*Python packages[\s\S]*Google TV[\s\S]*back up your database before you press Update[\s\S]*share one entry are listed in Admin > Scans and left alone[\s\S]*Known sign-in issue/);
    expect(notes).not.toMatch(/do not press Update/i);
  });
});

describe("release-apk.ps1 -Tv", () => {
  it("builds armeabi-v7a and arm64-v8a, and nothing else, unless -Abi says otherwise", () => {
    expect(script).toContain('$abiList = if ($Tv -and -not $PSBoundParameters.ContainsKey("Abi")) { "armeabi-v7a,arm64-v8a" } else { $Abi }');
  });

  it("checks the APK carries exactly those ABIs", () => {
    expect(script).toContain("$want = @($abiList -split ',')");
    expect(script).toMatch(/\$extra = @\(\$found \| Where-Object \{ \$want -notcontains \$_ \}\)/);
    expect(script).toMatch(/\$missing = @\(\$want \| Where-Object \{ \$found -notcontains \$_ \}\)/);
  });

  it("names the file F7FIVE0-tv-<version>.apk, which the phone-APK patterns do not match", () => {
    expect(script).toContain('"F7FIVE0-tv-$Version$suffix.apk"');
    expect(script).not.toContain("F7FIVE0-TV-");
    // The server's phone download and the Release workflow take F7FIVE0-<digits>...apk only.
    expect("F7FIVE0-tv-1.0.26.apk").not.toMatch(/^F7FIVE0-\d+\.\d+\.\d+(-armv7)?\.apk$/i);
    expect("F7FIVE0-tv-1.0.26.apk").not.toMatch(/^F7FIVE0-[0-9]/);
  });
});

describe("app.config.ts", () => {
  it("does not export Android Auto from TV: phone alone adds its metadata and TV removes the autolinked service", () => {
    expect(config).toContain('IS_TV ? ["./plugins/withoutAndroidAutoOnTv.js"] : ["./plugins/withAndroidAuto.js"]');
    const plugin = readFileSync(join(mobile, "plugins", "withoutAndroidAutoOnTv.js"), "utf8");
    expect(plugin).toContain('"expo.modules.f7five0auto.F7FIVE0BrowserService"');
    expect(plugin).toContain('"tools:node": "remove"');
    expect(plugin).toContain('"xmlns:tools"');
    expect(plugin).toContain('withAndroidManifest');
    const auto = readFileSync(join(mobile, "plugins", "withAndroidAuto.js"), "utf8");
    expect(auto).toContain('"com.google.android.gms.car.application"');
  });

  it("gives the TV build a launcher banner, and only the TV build", () => {
    expect(config).toMatch(/"@react-native-tvos\/config-tv", \{[^}]*isTV: IS_TV[^}]*androidTVBanner: "\.\/assets\/tv-banner\.png"/s);
    const png = readFileSync(join(mobile, "assets", "tv-banner.png"));
    expect(png.subarray(1, 4).toString()).toBe("PNG");
    expect(png.readUInt32BE(16) / png.readUInt32BE(20)).toBeCloseTo(16 / 9, 2); // IHDR width / height
  });

  it("leaves the phone build as it was: one ABI by script default, the Cast options provider only on the phone", () => {
    expect(script).toContain('[ValidateSet("arm64-v8a", "armeabi-v7a")][string]$Abi = "arm64-v8a"');
    expect(config).toContain('IS_TV ? { pinOnly: true } : { receiverAppId: "CC1AD845" }');
  });

  it("pins the Cast SDK in the TV build too (an unpinned '+' pulled a release that needs compileSdk 37)", () => {
    const plugin = readFileSync(join(mobile, "plugins", "withGoogleCast.js"), "utf8");
    const pinOnly = plugin.slice(plugin.indexOf("if (props.pinOnly)"), plugin.indexOf("const receiverAppId"));
    expect(pinOnly).toContain("pinCastFramework(");
    expect(pinOnly).not.toContain("withAndroidManifest");
  });
});
