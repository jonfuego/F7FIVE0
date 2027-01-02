// Run: node --test scripts/npm_audit_gate_scope.test.mjs
//
// Scope controls for the shipped mobile exceptions (Checker BLOCKER on c5ce956): an exception is
// only valid for its own package, its own advisory ids, the exact installed version (read from
// package-lock.json) and until its expiry. Each test drives the real gate entry point (`main`)
// against the real mobile/npm-audit-exceptions.json with a synthetic `npm audit` report and a
// synthetic lock, so a drift in any one of the four fails here.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { loadExceptions, main } from "./npm_audit_gate.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const shipped = JSON.parse(fs.readFileSync(path.join(ROOT, "mobile", "npm-audit-exceptions.json"), "utf8"));
const TODAY = "2026-12-24";
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "npm-audit-scope-"));
let n = 0;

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

const advisory = (name, id, severity = "high") => ({
  source: 1,
  name,
  severity,
  title: `${name} problem`,
  url: `https://github.com/advisories/${id.toLowerCase()}`,
  range: "<9.9.9",
});

// A one-package audit report: `pkg` installed at `nodes`, carrying `ids`.
const report = (pkg, ids, nodes) => ({
  vulnerabilities: { [pkg]: { nodes, via: ids.map((id) => advisory(pkg, id)) } },
});
// A lock that has these install paths at these versions.
const lock = (versions) => ({
  lockfileVersion: 3,
  packages: Object.fromEntries(Object.entries(versions).map(([p, v]) => [p, { version: v }])),
});

function gate(rep, lk, today = TODAY) {
  const id = ++n;
  const a = path.join(tmp, `audit-${id}.json`);
  const l = path.join(tmp, `lock-${id}.json`);
  fs.writeFileSync(a, JSON.stringify(rep));
  fs.writeFileSync(l, JSON.stringify(lk));
  return quietMain(["mobile", "--audit-json", a, "--lock", l, "--today", today]);
}

// The versions mobile/package-lock.json installs for each excepted package, written out here
// (not read from the exceptions file) so an edit that widens the file cannot widen this too.
const LOCKED = {
  "image-size": "1.2.1",
  "decode-uri-component": "0.2.2",
  uuid: "7.0.3",
  tar: "7.5.24",
  domutils: "3.2.2",
};
const idsOf = (e) => [...(e.advisories || []), ...(e.advisory ? [e.advisory] : [])];
const nodeOf = (e) => (e.nodes && e.nodes[0]) || `node_modules/${e.package}`;
const bump = (v) => v.replace(/\d+$/, (d) => String(Number(d) + 1));

test("every shipped exception names its package, advisory ids, exact version and the 2027-01-06 expiry", () => {
  const { exceptions, errors } = loadExceptions(shipped);
  assert.deepEqual(errors, []);
  assert.ok(exceptions.length >= 7);
  for (const e of exceptions) {
    const label = `${e.package} ${e.advisory || (e.advisories || []).join(",")}`;
    assert.ok(e.package, label);
    assert.ok(Array.isArray(e.versions) && e.versions.length > 0, `${label}: versions`);
    assert.deepEqual(e.versions, [LOCKED[e.package]], label);
    for (const v of e.versions) assert.match(v, /^\d+\.\d+\.\d+$/, `${label}: ${v} must be an exact version`);
    assert.equal(e.expires, "2027-01-06", label);
  }
});

test("the shipped versions are the ones the real lock installs, at every covered install path", () => {
  const real = JSON.parse(fs.readFileSync(path.join(ROOT, "mobile", "package-lock.json"), "utf8"));
  for (const e of loadExceptions(shipped).exceptions) {
    const at = e.nodes || [`node_modules/${e.package}`];
    for (const p of at) {
      const hit = real.packages[p];
      assert.ok(hit, `${e.package}: ${p} is not in mobile/package-lock.json`);
      assert.ok(e.versions.includes(hit.version), `${e.package} at ${p}: lock has ${hit.version}, exception lists ${e.versions}`);
    }
  }
});

test("control: each shipped exception passes at its listed version, path and ids", () => {
  for (const e of shipped.exceptions) {
    const p = nodeOf(e);
    assert.equal(gate(report(e.package, idsOf(e), [p]), lock({ [p]: LOCKED[e.package] })), 0, `${e.package} ${idsOf(e)[0]}`);
  }
});

test("version drift: a different installed version fails, for every shipped exception", () => {
  for (const e of shipped.exceptions) {
    const p = nodeOf(e);
    for (const v of [bump(LOCKED[e.package]), "0.0.1", "99.0.0"]) {
      assert.equal(gate(report(e.package, idsOf(e), [p]), lock({ [p]: v })), 1, `${e.package} at ${v}`);
    }
  }
});

test("version drift on the two exceptions the Checker named", () => {
  assert.equal(gate(report("domutils", ["GHSA-42H4-GPJH-8XHF"], ["node_modules/domutils"]), lock({ "node_modules/domutils": "3.2.2" })), 0);
  assert.equal(gate(report("domutils", ["GHSA-42H4-GPJH-8XHF"], ["node_modules/domutils"]), lock({ "node_modules/domutils": "3.2.3" })), 1);
  assert.equal(gate(report("domutils", ["GHSA-42H4-GPJH-8XHF"], ["node_modules/domutils"]), lock({ "node_modules/domutils": "4.1.0" })), 1);
  assert.equal(gate(report("uuid", ["GHSA-w5hq-g745-h8pq"], ["node_modules/uuid"]), lock({ "node_modules/uuid": "7.0.3" })), 0);
  assert.equal(gate(report("uuid", ["GHSA-w5hq-g745-h8pq"], ["node_modules/uuid"]), lock({ "node_modules/uuid": "7.0.4" })), 1);
  assert.equal(gate(report("uuid", ["GHSA-w5hq-g745-h8pq"], ["node_modules/uuid"]), lock({ "node_modules/uuid": "13.0.0" })), 1);
});

test("a version the lock does not know (no lock entry, or an unreadable lock) is not covered", () => {
  const rep = report("uuid", ["GHSA-w5hq-g745-h8pq"], ["node_modules/uuid"]);
  assert.equal(gate(rep, lock({})), 1, "no lock entry for the install path");
  assert.equal(gate(rep, { lockfileVersion: 3 }), 1, "a lock with no packages");
  assert.equal(gate(report("uuid", ["GHSA-w5hq-g745-h8pq"], []), lock({ "node_modules/uuid": "7.0.3" })), 1, "a report that names no install path");
});

test("wrong package: the uuid advisory id reported against another package is not excepted", () => {
  const lk = lock({ "node_modules/uuid": "7.0.3" });
  assert.equal(gate(report("uuid", ["GHSA-w5hq-g745-h8pq"], ["node_modules/uuid"]), lk), 0);
  assert.equal(gate(report("some-runtime-lib", ["GHSA-w5hq-g745-h8pq"], ["node_modules/uuid"]), lk), 1);
});

test("wrong package: a domutils advisory id reported against another package is not excepted", () => {
  const lk = lock({ "node_modules/domutils": "3.2.2" });
  assert.equal(gate(report("some-runtime-lib", ["GHSA-42H4-GPJH-8XHF"], ["node_modules/domutils"]), lk), 1);
});

test("wrong package, every shipped exception: its ids under another package fail", () => {
  for (const e of shipped.exceptions) {
    const p = nodeOf(e);
    assert.equal(gate(report("not-" + e.package, idsOf(e), [p]), lock({ [p]: LOCKED[e.package] })), 1, e.package);
  }
});

test("another advisory in an excepted package fails, even at the listed version", () => {
  for (const e of shipped.exceptions) {
    const p = nodeOf(e);
    const lk = lock({ [p]: LOCKED[e.package] });
    assert.equal(gate(report(e.package, [...idsOf(e), "GHSA-NEW0-NEW0-NEW0"], [p]), lk), 1, e.package);
    assert.equal(gate(report(e.package, ["GHSA-NEW0-NEW0-NEW0"], [p]), lk), 1, e.package);
  }
});

test("expired: the shipped exceptions stop covering the day after 2027-01-06, and cover that day", () => {
  for (const e of shipped.exceptions) {
    const p = nodeOf(e);
    const rep = report(e.package, idsOf(e), [p]);
    const lk = lock({ [p]: LOCKED[e.package] });
    assert.equal(gate(rep, lk, "2027-01-06"), 0, `${e.package} on the last day`);
    assert.equal(gate(rep, lk, "2027-01-07"), 1, `${e.package} the day after`);
  }
});

test("loadExceptions: an exception must carry a package, advisory ids and an exact version", () => {
  const base = { advisory: "GHSA-AAAA-BBBB-CCCC", package: "braces", versions: ["1.0.0"], reason: "r", scope: "build", expires: "2026-12-31" };
  assert.deepEqual(loadExceptions({ exceptions: [base] }).errors, []);
  const bad = [
    [{ ...base, versions: undefined }, /versions/],
    [{ ...base, versions: [] }, /versions/],
    [{ ...base, versions: "1.0.0" }, /versions/],
    [{ ...base, versions: ["^1.0.0"] }, /exact/],
    [{ ...base, versions: ["1.x"] }, /exact/],
    [{ ...base, versions: ["*"] }, /exact/],
    [{ ...base, versions: [">=1.0.0 <2.0.0"] }, /exact/],
    [{ ...base, package: undefined }, /package/],
    [{ ...base, advisory: undefined }, /advisory/],
    [{ ...base, advisory: undefined, advisories: undefined }, /advisory/],
  ];
  for (const [e, pattern] of bad) {
    const { errors } = loadExceptions({ exceptions: [e] });
    assert.ok(errors.some((m) => pattern.test(m)), `${JSON.stringify(e)} should fail on ${pattern}: ${errors}`);
  }
});

// HQ f7-audit-scope: "drop the dead plist exception". The plist advisory (GHSA-RWWR-MCMF-WHXP) was
// a spent exception that main dropped in 1.0.28 (e73e559); the version-bound branch was cut before
// that and still carried it. It must not come back: a listed exception for a finding the audit no
// longer reports is dead weight that would cover the advisory if it ever returned on another chain.
test("the dead plist exception is gone from the shipped exceptions", () => {
  assert.deepEqual(shipped.exceptions.filter((e) => e.package === "plist" || idsOf(e).includes("GHSA-RWWR-MCMF-WHXP")), []);
});

// Release 1.0.29 (record v5): nine high advisories landed after 1.0.28 and turned the live mobile gate
// red: js-yaml GHSA-2XRW-5P2Q-H55J (3.x below 3.15.3, 4.x below 4.3.3) and eight node-forge ones
// (the newest range is <1.5.0). They are fixed with npm overrides, not excepted. This reads the lock
// and package.json, so it runs offline and does not depend on today's advisory database: it fails
// when the lock goes back to a hit version, when an override is dropped, or when an exception is
// added to cover either package instead of the fix.
const lockPackages = JSON.parse(fs.readFileSync(path.join(ROOT, "mobile", "package-lock.json"), "utf8")).packages;
const mobilePkg = JSON.parse(fs.readFileSync(path.join(ROOT, "mobile", "package.json"), "utf8"));
const installed = (name) =>
  Object.entries(lockPackages)
    .filter(([p]) => p === `node_modules/${name}` || p.endsWith(`/node_modules/${name}`))
    .map(([p, v]) => ({ path: p, version: v.version }));
const semverParts = (v) => v.split("-")[0].split(".").map(Number);
const atLeast = (v, floor) => {
  const a = semverParts(v);
  const b = semverParts(floor);
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] > b[i];
  return true;
};

test("mobile lock: js-yaml and node-forge are at a patched version everywhere", () => {
  const forge = installed("node-forge");
  const yaml = installed("js-yaml");
  assert.ok(forge.length >= 1, "node-forge should still be installed (expo's CLI needs it)");
  assert.ok(yaml.length >= 1, "js-yaml should still be installed");
  for (const f of forge) assert.ok(atLeast(f.version, "1.5.0"), `${f.path} is ${f.version}; node-forge needs 1.5.0 or later`);
  for (const y of yaml) {
    const floor = y.version.startsWith("3.") ? "3.15.3" : "4.3.3";
    assert.ok(y.version.startsWith("3.") || y.version.startsWith("4."), `${y.path} is ${y.version}: a new major needs a look`);
    assert.ok(atLeast(y.version, floor), `${y.path} is ${y.version}; js-yaml needs ${floor} or later`);
  }
});

test("mobile overrides keep js-yaml (both lines) and node-forge on fixed versions, and no exception hides them", () => {
  const o = mobilePkg.overrides;
  assert.ok(atLeast(o["node-forge"], "1.5.0"), `node-forge override ${o["node-forge"]}`);
  assert.ok(atLeast(o["js-yaml@^3.0.0"], "3.15.3") && o["js-yaml@^3.0.0"].startsWith("3."), `js-yaml 3 override ${o["js-yaml@^3.0.0"]}`);
  assert.ok(atLeast(o["js-yaml@^4.0.0"], "4.3.3") && o["js-yaml@^4.0.0"].startsWith("4."), `js-yaml 4 override ${o["js-yaml@^4.0.0"]}`);
  assert.deepEqual(shipped.exceptions.filter((e) => e.package === "js-yaml" || e.package === "node-forge"), []);
});
