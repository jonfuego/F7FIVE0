// Run: node --test scripts/npm_audit_gate.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { HARD_EXPIRY, evaluate, loadExceptions, main, parseAdvisories } from "./npm_audit_gate.mjs";

const advisory = (source, name, severity, ghsa) => ({
  source,
  name,
  severity,
  title: `${name} problem`,
  url: `https://github.com/advisories/${ghsa}`,
  range: "<=1.0.0",
});

// The installed versions the scope check reads from package-lock.json.
const lockOf = (versions) => ({
  lockfileVersion: 3,
  packages: Object.fromEntries(Object.entries(versions).map(([p, v]) => [p, { version: v }])),
});
const LOCK = lockOf({ "node_modules/braces": "1.0.0", "node_modules/image-size": "1.0.0" });

const REPORT = {
  auditReportVersion: 2,
  vulnerabilities: {
    braces: { nodes: ["node_modules/braces"], via: [advisory(1, "braces", "high", "GHSA-aaaa-bbbb-cccc")] },
    // Affected only through braces: a string in `via` is not an advisory.
    micromatch: { via: ["braces"] },
    "image-size": {
      nodes: ["node_modules/image-size"],
      via: [
        advisory(2, "image-size", "high", "GHSA-dddd-eeee-ffff"),
        advisory(3, "image-size", "high", "GHSA-gggg-hhhh-iiii"),
      ],
    },
    postcss: { via: [advisory(4, "postcss", "moderate", "GHSA-jjjj-kkkk-llll")] },
    // The same advisory reported under a second package is counted once.
    "other-pkg": { via: [advisory(1, "braces", "high", "GHSA-aaaa-bbbb-cccc")] },
  },
};

const good = (extra = {}) => ({
  advisory: "GHSA-aaaa-bbbb-cccc",
  package: "braces",
  versions: ["1.0.0"],
  reason: "no patched release",
  scope: "build",
  expires: "2026-12-31",
  ...extra,
});

test("parseAdvisories keeps only real advisories, once each, with their severity", () => {
  const found = parseAdvisories(REPORT);
  assert.deepEqual(found.map((a) => a.id), [
    "GHSA-AAAA-BBBB-CCCC",
    "GHSA-DDDD-EEEE-FFFF",
    "GHSA-GGGG-HHHH-IIII",
    "GHSA-JJJJ-KKKK-LLLL",
  ]);
  assert.equal(found[0].package, "braces");
  assert.equal(found[3].severity, "moderate");
});

test("parseAdvisories copes with an empty or odd report", () => {
  assert.deepEqual(parseAdvisories({}), []);
  assert.deepEqual(parseAdvisories(null), []);
  assert.deepEqual(parseAdvisories({ vulnerabilities: { x: { via: [null, 7, "y"] } } }), []);
});

test("an unlisted high advisory fails the gate", () => {
  const verdict = evaluate(parseAdvisories(REPORT), [], "2026-10-12");
  assert.equal(verdict.failures.length, 3);
  assert.ok(verdict.failures.every((f) => f.why === "no exception listed"));
  assert.equal(verdict.ungated, 1, "the moderate one is counted, not gated");
});

const imageSize = (advisory) => good({ advisory, package: "image-size" });

test("a listed, unexpired exception passes, by advisory id", () => {
  const { exceptions, errors } = loadExceptions({
    exceptions: [good(), imageSize("ghsa-dddd-eeee-ffff"), imageSize("GHSA-gggg-hhhh-iiii")],
  });
  assert.deepEqual(errors, []);
  const verdict = evaluate(parseAdvisories(REPORT, LOCK), exceptions, "2026-10-12");
  assert.equal(verdict.failures.length, 0);
  assert.equal(verdict.accepted.length, 3);
});

test("a package-wide exception (no advisory ids) is no longer accepted", () => {
  const { errors } = loadExceptions({
    exceptions: [{ package: "braces", versions: ["1.0.0"], reason: "r", scope: "build", expires: "2026-12-31" }],
  });
  assert.ok(errors.some((e) => /advisory/.test(e)), errors.join("; "));
});

test("an expired exception stops covering the advisory", () => {
  const { exceptions } = loadExceptions({
    exceptions: [good({ expires: "2026-10-11" }), imageSize("GHSA-dddd-eeee-ffff"), imageSize("GHSA-gggg-hhhh-iiii")],
  });
  const verdict = evaluate(parseAdvisories(REPORT, LOCK), exceptions, "2026-10-12");
  assert.equal(verdict.failures.length, 1);
  assert.match(verdict.failures[0].why, /expired on 2026-10-11/);
  assert.equal(verdict.failures[0].advisory.package, "braces");
});

test("the last day is still valid, the next day is not", () => {
  const { exceptions } = loadExceptions({ exceptions: [good({ expires: "2026-12-31" })] });
  const advisories = parseAdvisories({ vulnerabilities: { braces: REPORT.vulnerabilities.braces } }, LOCK);
  assert.equal(evaluate(advisories, exceptions, "2026-12-31").failures.length, 0);
  assert.equal(evaluate(advisories, exceptions, "2027-01-01").failures.length, 1);
});

test("an exception that matches nothing is reported as unused, not failed", () => {
  const { exceptions } = loadExceptions({ exceptions: [good({ advisory: "GHSA-zzzz-zzzz-zzzz" })] });
  const verdict = evaluate([], exceptions, "2026-10-12");
  assert.equal(verdict.failures.length, 0);
  assert.equal(verdict.unused.length, 1);
});

test("moderate and low advisories are not gated", () => {
  const advisories = parseAdvisories({
    vulnerabilities: { postcss: { via: [advisory(4, "postcss", "moderate", "GHSA-jjjj-kkkk-llll")] } },
  });
  assert.equal(evaluate(advisories, [], "2026-10-12").failures.length, 0);
});

test("a critical advisory is gated like a high one", () => {
  const advisories = parseAdvisories({
    vulnerabilities: { evil: { via: [advisory(9, "evil", "critical", "GHSA-crit-crit-crit")] } },
  });
  assert.equal(evaluate(advisories, [], "2026-10-12").failures.length, 1);
});

test("loadExceptions rejects a bad entry", () => {
  const cases = [
    [{ advisory: "GHSA-a", scope: "build", expires: "2026-12-31" }, /reason/],
    [{ advisory: "GHSA-a", reason: "r", expires: "2026-12-31" }, /scope/],
    [{ advisory: "GHSA-a", reason: "r", scope: "dev", expires: "2026-12-31" }, /scope/],
    [{ reason: "r", scope: "build", expires: "2026-12-31" }, /advisory/],
    [{ advisory: "GHSA-a", reason: "r", scope: "build" }, /expires/],
    [{ advisory: "GHSA-a", reason: "r", scope: "build", expires: "soon" }, /expires/],
    [{ advisory: "GHSA-a", reason: "r", scope: "build", expires: "2026-13-45" }, /expires/],
    [{ advisory: "GHSA-a", reason: "r", scope: "build", expires: "2027-01-07" }, /hard cap/],
  ];
  for (const [entry, pattern] of cases) {
    const { errors } = loadExceptions({ exceptions: [entry] });
    assert.ok(errors.some((e) => pattern.test(e)), `${JSON.stringify(entry)} should fail on ${pattern}`);
  }
  assert.ok(loadExceptions({}).errors.length > 0);
  assert.ok(loadExceptions({ exceptions: "no" }).errors.length > 0);
});

test("the hard cap itself is allowed", () => {
  assert.equal(HARD_EXPIRY, "2027-01-06");
  assert.deepEqual(loadExceptions({ exceptions: [good({ expires: HARD_EXPIRY })] }).errors, []);
});

test("every shipped exceptions file is valid, runtime or build, with a reason and a capped expiry", () => {
  const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
  for (const app of ["frontend", "mobile"]) {
    const doc = JSON.parse(fs.readFileSync(path.join(root, app, "npm-audit-exceptions.json"), "utf8"));
    const { exceptions, errors } = loadExceptions(doc);
    assert.deepEqual(errors, [], `${app}/npm-audit-exceptions.json`);
    for (const e of exceptions) {
      assert.ok(e.reason.length > 20, `${app}: ${e.advisory || e.package} needs a real reason`);
      assert.ok(e.expires <= HARD_EXPIRY);
    }
  }
});

test("main fails on an audit report with an unlisted high advisory and passes a clean one", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "npm-audit-gate-"));
  const dirty = path.join(dir, "dirty.json");
  const clean = path.join(dir, "clean.json");
  fs.writeFileSync(dirty, JSON.stringify({
    vulnerabilities: { sneaky: { via: [advisory(77, "sneaky", "high", "GHSA-not-listed-here")] } },
  }));
  fs.writeFileSync(clean, JSON.stringify({ vulnerabilities: {} }));
  const quiet = (fn) => {
    const { log, error } = console;
    console.log = () => {};
    console.error = () => {};
    try {
      return fn();
    } finally {
      console.log = log;
      console.error = error;
    }
  };
  assert.equal(quiet(() => main(["frontend", "--audit-json", dirty])), 1);
  assert.equal(quiet(() => main(["frontend", "--audit-json", clean])), 0);
  assert.equal(quiet(() => main(["mobile", "--audit-json", clean])), 0);
  assert.equal(quiet(() => main(["nope"])), 2);
});

test("main fails when the audit gives no usable report", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "npm-audit-gate-"));
  const broken = path.join(dir, "broken.json");
  fs.writeFileSync(broken, "not json");
  const { log, error } = console;
  console.log = () => {};
  console.error = () => {};
  try {
    assert.equal(main(["frontend", "--audit-json", broken]), 1);
  } finally {
    console.log = log;
    console.error = error;
  }
});

// S-2 (Sentinel gate v2): the tar exception must cover only the @expo/cli > tar chain, not
// "tar" wherever it turns up.
const CLI_TAR = "node_modules/@expo/cli/node_modules/tar";
const tarReport = (nodes) => ({
  vulnerabilities: {
    tar: { nodes, via: [advisory(90, "tar", "high", "GHSA-tar0-tar0-tar0")] },
    "@expo/cli": { nodes: ["node_modules/@expo/cli"], via: ["tar"] },
  },
});
const tarScoped = () => ({
  package: "tar",
  advisory: "GHSA-tar0-tar0-tar0",
  versions: ["7.5.24"],
  reason: "Build machine only: expo -> @expo/cli -> tar; no fixed 7.x",
  scope: "build",
  expires: "2026-12-31",
  nodes: [CLI_TAR],
});
// A lock with tar 7.5.24 at every path the tests report it on, so only the path is under test.
const TAR_LOCK = lockOf({
  [CLI_TAR]: "7.5.24",
  "node_modules/tar": "7.5.24",
  "node_modules/some-app/node_modules/tar": "7.5.24",
  "node_modules/expo-router/node_modules/tar": "7.5.24",
});

test("parseAdvisories records where the package is installed, and the lock's version there", () => {
  const [a] = parseAdvisories(tarReport([CLI_TAR]), TAR_LOCK);
  assert.deepEqual(a.nodes, [CLI_TAR]);
  assert.deepEqual(a.versions, ["7.5.24"]);
  assert.deepEqual(parseAdvisories(tarReport([CLI_TAR]))[0].versions, [null], "no lock, no version");
  assert.deepEqual(parseAdvisories({ vulnerabilities: { x: { via: [advisory(1, "x", "high", "GHSA-xxxx-xxxx-xxxx")] } } })[0].nodes, []);
});

test("an exception with nodes covers the listed install path only", () => {
  const { exceptions, errors } = loadExceptions({ exceptions: [tarScoped()] });
  assert.deepEqual(errors, []);
  const at = (nodes) => evaluate(parseAdvisories(tarReport(nodes), TAR_LOCK), exceptions, "2026-12-19");
  assert.equal(at([CLI_TAR]).failures.length, 0);
  assert.equal(at([CLI_TAR]).accepted.length, 1);
  // A second tar copy (a runtime chain, say) is not covered by the @expo/cli review.
  assert.equal(at(["node_modules/tar"]).failures.length, 1);
  assert.equal(at([CLI_TAR, "node_modules/some-app/node_modules/tar"]).failures.length, 1);
  // A report that names no location is not covered either.
  assert.equal(at([]).failures.length, 1);
});

test("loadExceptions rejects a bad nodes list", () => {
  for (const nodes of [[], "node_modules/tar", [""], [7]]) {
    const { errors } = loadExceptions({ exceptions: [{ ...tarScoped(), nodes }] });
    assert.ok(errors.some((e) => /nodes must be/.test(e)), JSON.stringify(nodes));
  }
});

// The 21 high advisories npm audit reported on tar 7.5.24 (the @expo/cli copy) on 2026-12-19,
// the set Jon approved on 12-19 ("only the 21 known warnings and only for Expo's build tool").
// Not derived from the exceptions file: the test must catch an edit that widens that file.
const APPROVED_TAR_IDS = [
  "GHSA-25MM-R35J-6HGM", "GHSA-343G-5V7X-X325", "GHSA-3WWJ-8J6R-Q339", "GHSA-4PF9-5FPX-XMR6",
  "GHSA-5QXQ-CGM8-6J7R", "GHSA-6WWR-G865-F46R", "GHSA-72FP-85CC-G945", "GHSA-7C32-79XJ-J3JP",
  "GHSA-9239-V992-P74F", "GHSA-98V3-7XJR-FG83", "GHSA-9HMX-4F52-V64X", "GHSA-FFHW-4R4Q-5CWV",
  "GHSA-GVRF-JX37-RJV5", "GHSA-HQGX-P3R3-2CFG", "GHSA-JMJ2-9C5Q-VW73", "GHSA-MHQM-9WJ8-W7R4",
  "GHSA-MPG7-VG3P-WC3M", "GHSA-QV2W-FC3H-PM27", "GHSA-RGJP-P5J7-W36X", "GHSA-WPWG-R92P-FJJH",
  "GHSA-XM6H-2993-3CH9",
];

function quietMain(args) {
  const { log, error } = console;
  console.log = () => {};
  console.error = () => {};
  try {
    return main(args);
  } finally {
    console.log = log;
    console.error = error;
  }
}

const shippedTar = () => {
  const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
  const doc = JSON.parse(fs.readFileSync(path.join(root, "mobile", "npm-audit-exceptions.json"), "utf8"));
  return loadExceptions(doc).exceptions.filter((e) => e.package === "tar");
};

// An audit report with these tar advisories on these install paths, as `npm audit --json` shapes it.
const tarAudit = (ids, nodes, pkg = "tar") => ({
  vulnerabilities: {
    [pkg]: { nodes, via: ids.map((id, i) => advisory(100 + i, pkg, "high", id.toLowerCase())) },
  },
});

test("the shipped mobile tar exception names the 21 approved advisory IDs, on @expo/cli's tar only", () => {
  const tar = shippedTar();
  assert.equal(tar.length, 1);
  assert.deepEqual(tar[0].nodes, [CLI_TAR]);
  assert.deepEqual([...tar[0].advisories].sort(), [...APPROVED_TAR_IDS].sort());
  assert.equal(new Set(tar[0].advisories).size, 21);
});

test("the shipped tar exception records Jon's approval, the expiry and the reason", () => {
  const [tar] = shippedTar();
  assert.match(tar.reason, /Approved by Jon 12-19/);
  assert.match(tar.reason, /2027-01-06/);
  assert.match(tar.reason, /only the 21 known warnings and only for Expo's build tool/);
  assert.match(tar.reason, /no fixed 7\.x/);
  assert.equal(tar.expires, "2027-01-06");
  assert.equal(tar.scope, "build");
});

test("the gate passes the 21 approved tar advisories on the @expo/cli copy", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "npm-audit-gate-"));
  const file = path.join(dir, "tar21.json");
  fs.writeFileSync(file, JSON.stringify(tarAudit(APPROVED_TAR_IDS, [CLI_TAR])));
  assert.equal(quietMain(["mobile", "--audit-json", file, "--today", "2026-12-19"]), 0);
});

test("a NEW tar advisory fails the gate, even on the @expo/cli copy", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "npm-audit-gate-"));
  const file = path.join(dir, "tar22.json");
  const ids = [...APPROVED_TAR_IDS, "GHSA-NEW0-TAR0-ADV0"];
  fs.writeFileSync(file, JSON.stringify(tarAudit(ids, [CLI_TAR])));
  assert.equal(quietMain(["mobile", "--audit-json", file, "--today", "2026-12-19"]), 1);

  // And the gate names the new one, not the 21.
  const advisories = parseAdvisories(tarAudit(ids, [CLI_TAR]), TAR_LOCK);
  const verdict = evaluate(advisories, shippedTar(), "2026-12-19");
  assert.deepEqual(verdict.failures.map((f) => f.advisory.id), ["GHSA-NEW0-TAR0-ADV0"]);
  assert.equal(verdict.accepted.length, 21);
});

test("an approved tar ID on any other install path still fails the gate", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "npm-audit-gate-"));
  const run = (name, nodes) => {
    const file = path.join(dir, `${name}.json`);
    fs.writeFileSync(file, JSON.stringify(tarAudit(APPROVED_TAR_IDS, nodes)));
    return quietMain(["mobile", "--audit-json", file, "--today", "2026-12-19"]);
  };
  assert.equal(run("top", ["node_modules/tar"]), 1, "a top-level tar copy is not excepted");
  assert.equal(run("second", [CLI_TAR, "node_modules/expo-router/node_modules/tar"]), 1, "a second copy is not excepted");
  assert.equal(run("none", []), 1, "a report with no location is not excepted");
});

test("an approved tar ID reported against a different package is not excepted", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "npm-audit-gate-"));
  const file = path.join(dir, "other-pkg.json");
  fs.writeFileSync(file, JSON.stringify(tarAudit(APPROVED_TAR_IDS.slice(0, 1), [CLI_TAR], "some-runtime-lib")));
  assert.equal(quietMain(["mobile", "--audit-json", file, "--today", "2026-12-19"]), 1);
});

test("an exception can list advisory IDs: only those IDs, only on its nodes", () => {
  const entry = { ...tarScoped(), package: "braces", advisory: undefined, advisories: ["ghsa-aaaa-bbbb-cccc"], versions: ["1.0.0"], nodes: ["node_modules/braces"] };
  const { exceptions, errors } = loadExceptions({ exceptions: [entry] });
  assert.deepEqual(errors, []);
  assert.deepEqual(exceptions[0].advisories, ["GHSA-AAAA-BBBB-CCCC"]);
  const report = (ids, nodes) => ({
    vulnerabilities: {
      braces: { nodes, via: ids.map((id, i) => advisory(i, "braces", "high", id)) },
    },
  });
  const run = (ids, nodes) => evaluate(parseAdvisories(report(ids, nodes), LOCK), exceptions, "2026-12-19");
  assert.equal(run(["GHSA-aaaa-bbbb-cccc"], ["node_modules/braces"]).failures.length, 0);
  assert.equal(run(["GHSA-aaaa-bbbb-cccc", "GHSA-zzzz-zzzz-zzzz"], ["node_modules/braces"]).failures.length, 1);
  assert.equal(run(["GHSA-aaaa-bbbb-cccc"], ["node_modules/other/node_modules/braces"]).failures.length, 1);
});

test("a listed advisory ID that no longer appears is reported, so the list shrinks", () => {
  const { exceptions } = loadExceptions({
    exceptions: [{ ...good(), advisory: undefined, advisories: ["GHSA-aaaa-bbbb-cccc", "GHSA-gone-gone-gone"] }],
  });
  const verdict = evaluate(parseAdvisories({ vulnerabilities: { braces: REPORT.vulnerabilities.braces } }, LOCK), exceptions, "2026-10-12");
  assert.equal(verdict.failures.length, 0);
  assert.deepEqual(verdict.unusedIds, ["GHSA-GONE-GONE-GONE"]);
});

test("loadExceptions rejects a bad advisories list", () => {
  for (const advisories of [[], "GHSA-a", [""], [7]]) {
    const { errors } = loadExceptions({ exceptions: [{ ...tarScoped(), advisories }] });
    assert.ok(errors.some((e) => /advisories must be/.test(e)), JSON.stringify(advisories));
  }
});
