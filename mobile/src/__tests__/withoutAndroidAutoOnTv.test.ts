// Runs the TV-only config plugin on a manifest shaped the way Expo hands it to
// withAndroidManifest: modResults is { manifest: { $: {...}, application: [...] } }.
// The 1.0.26 plugin wrote cfg.modResults.$["xmlns:tools"] (one level too high), so
// `EXPO_TV=1 expo prebuild` stopped with "Cannot set properties of undefined (setting
// 'xmlns:tools')". The text-only checks in tvBuild.test.ts could not see that.
const SERVICE = "expo.modules.f7five0auto.F7FIVE0BrowserService";
const TOOLS_NS = "http://schemas.android.com/tools";

// Keep the real AndroidConfig helpers; run the mod callback immediately on the config
// the test supplies instead of waiting for Expo's mod compiler.
jest.mock("@expo/config-plugins", () => {
  const actual = jest.requireActual("@expo/config-plugins");
  return {
    ...actual,
    withAndroidManifest: (config: unknown, action: (cfg: unknown) => unknown) => action(config),
  };
});

type Service = { $: Record<string, string> };
type Manifest = {
  manifest: {
    $: Record<string, string>;
    application: { $: Record<string, string>; service?: Service[] }[];
  };
};

// eslint-disable-next-line @typescript-eslint/no-require-imports
const withoutAndroidAutoOnTv = require("../../plugins/withoutAndroidAutoOnTv.js");

function manifestConfig(services?: Service[]): { modResults: Manifest } {
  return {
    modResults: {
      manifest: {
        $: { "xmlns:android": "http://schemas.android.com/apk/res/android" },
        application: [{ $: { "android:name": ".MainApplication" }, ...(services ? { service: services } : {}) }],
      },
    },
  };
}

describe("withoutAndroidAutoOnTv on a real manifest-shaped modResults", () => {
  it("declares xmlns:tools on <manifest> and marks the Auto service for removal", () => {
    const out = withoutAndroidAutoOnTv(manifestConfig());
    const { manifest } = out.modResults as Manifest;
    expect(manifest.$["xmlns:tools"]).toBe(TOOLS_NS);
    expect(manifest.$["xmlns:android"]).toBe("http://schemas.android.com/apk/res/android");
    expect(manifest.application[0].service).toEqual([{ $: { "android:name": SERVICE, "tools:node": "remove" } }]);
    // Nothing is written beside <manifest>.
    expect(Object.keys(out.modResults)).toEqual(["manifest"]);
  });

  it("replaces an existing Auto service entry and keeps the other services", () => {
    const other = { $: { "android:name": "com.example.OtherService" } };
    const out = withoutAndroidAutoOnTv(
      manifestConfig([{ $: { "android:name": SERVICE, "android:exported": "true" } }, other]),
    );
    const services = (out.modResults as Manifest).manifest.application[0].service as Service[];
    expect(services.filter((s) => s.$["android:name"] === SERVICE)).toEqual([
      { $: { "android:name": SERVICE, "tools:node": "remove" } },
    ]);
    expect(services).toContain(other);
    expect(services).toHaveLength(2);
  });
});
