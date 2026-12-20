/* The local Auto module is autolinked even when withAndroidAuto is left out of
 * the TV prebuild. Remove its exported service from the merged TV manifest.
 * The phone build never loads this plugin and keeps its Auto support.
 */
const { withAndroidManifest, AndroidConfig } = require("@expo/config-plugins");

const SERVICE = "expo.modules.f7five0auto.F7FIVE0BrowserService";

module.exports = function withoutAndroidAutoOnTv(config) {
  return withAndroidManifest(config, (cfg) => {
    const app = AndroidConfig.Manifest.getMainApplicationOrThrow(cfg.modResults);
    cfg.modResults.manifest.$["xmlns:tools"] = "http://schemas.android.com/tools";
    app.service = (app.service || []).filter((service) => service.$["android:name"] !== SERVICE);
    app.service.push({ $: { "android:name": SERVICE, "tools:node": "remove" } });
    return cfg;
  });
};
