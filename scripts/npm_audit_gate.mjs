#!/usr/bin/env node
// CI gate: run `npm audit --omit=dev --json` for the web app or the phone app
// and fail on any high or critical advisory that is not listed (and unexpired)
// in <app>/npm-audit-exceptions.json. The npm twin of scripts/pip_audit_gate.py.
//
//   node scripts/npm_audit_gate.mjs frontend
//   node scripts/npm_audit_gate.mjs mobile
//
// Exceptions file shape:
//   { "exceptions": [
//       { "package": "name",                     // required: the package the advisory is reported against
//         "advisory": "GHSA-xxxx-xxxx-xxxx",     // one id, and/or
//         "advisories": ["GHSA-..."],            // a list of ids of that package (at least one id in all;
//                                                // a new advisory in the same package still fails)
//         "versions": ["1.2.3"],                 // required: the exact installed version(s), read from
//                                                // <app>/package-lock.json at each install path; no ranges
//         "reason": "why it is accepted for now",
//         "nodes": ["node_modules/a/node_modules/name"], // optional: only these install paths are covered;
//                                                        // a copy anywhere else fails the gate
//         "scope": "runtime" | "build",          // runtime = ships in the app; build = dev machine tooling
//         "expires": "YYYY-MM-DD" } ] }          // on or before 2027-01-06
//
// Rules, enforced here:
//   - every entry needs a package, advisory ids, exact installed versions, a reason,
//     a scope, a real date, and an expiry no later than HARD_EXPIRY;
//   - an entry covers a finding only when the package, the advisory id, the installed
//     version (from the lock, at every place npm audit says the package is installed)
//     and the date all match; a version bump, another package carrying the same id, or
//     another advisory in the same package fails the gate;
//   - an expired entry stops matching, so the advisory fails the gate again and
//     forces a re-review;
//   - moderate and low advisories are counted, not gated;
//   - npm audit not answering (no network, registry down) fails the gate: a gate
//     that cannot run must not pass.
//
// Dev tooling that is not in `dependencies` is already out of scope
// (`--omit=dev`); Expo's build tools (Metro, the Expo CLI) are in `dependencies`,
// which is why they show up here and carry `build` exceptions.

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

export const HARD_EXPIRY = "2027-01-06";
export const GATED = new Set(["high", "critical"]);
export const APPS = ["frontend", "mobile"];

const DATE = /^\d{4}-\d{2}-\d{2}$/;
// An exact release (1.2.3, 7.5.24, 5.0.0-beta.1); never a range, a wildcard or a tag.
const EXACT_VERSION = /^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$/;

/** Pull the distinct advisories out of `npm audit --json` output (report
 * version 2). A vulnerability's `via` holds advisory objects (the real findings)
 * and strings (packages that are only affected through another package); only
 * the objects are advisories. `lock` is the parsed package-lock.json: each install
 * path's version is read from it into `versions` (null when the lock has none), in
 * the same order as `nodes`. */
export function parseAdvisories(report, lock = null) {
  const found = new Map();
  const vulnerabilities = (report && report.vulnerabilities) || {};
  const locked = (lock && lock.packages && typeof lock.packages === "object" && lock.packages) || {};
  for (const [pkg, vuln] of Object.entries(vulnerabilities)) {
    for (const via of vuln.via || []) {
      if (!via || typeof via !== "object") continue;
      const url = String(via.url || "");
      const id = (url.split("/").pop() || String(via.source || "")).toUpperCase();
      if (!id) continue;
      if (!found.has(id)) {
        found.set(id, {
          id,
          package: via.name || pkg,
          severity: String(via.severity || "").toLowerCase(),
          title: via.title || "",
          range: via.range || "",
          nodes: new Set(),
        });
      }
      // Where the affected package is installed (npm's `nodes`, lock-style paths such as
      // node_modules/@expo/cli/node_modules/tar). An advisory seen under several packages
      // collects every location.
      const owner = vulnerabilities[via.name || pkg] || vuln;
      for (const n of owner.nodes || []) found.get(id).nodes.add(String(n));
    }
  }
  return [...found.values()]
    .map((a) => {
      const nodes = [...a.nodes].sort();
      const versions = nodes.map((n) => {
        const v = locked[n] && locked[n].version;
        return typeof v === "string" && v ? v : null;
      });
      return { ...a, nodes, versions };
    })
    .sort((a, b) => a.id.localeCompare(b.id));
}

/** Validate an exceptions document. Returns { exceptions, errors }. */
export function loadExceptions(doc) {
  const errors = [];
  const list = doc && Array.isArray(doc.exceptions) ? doc.exceptions : null;
  if (!list) return { exceptions: [], errors: ['exceptions file needs an "exceptions" array'] };
  const exceptions = [];
  list.forEach((e, i) => {
    const label = `exceptions[${i}] (${(e && (e.advisory || e.package)) || "?"})`;
    if (!e || typeof e !== "object") return errors.push(`${label}: not an object`);
    if (typeof e.package !== "string" || !e.package.trim()) errors.push(`${label}: needs the "package" the advisory is reported against`);
    let advisories = null;
    if (e.advisories !== undefined) {
      if (!Array.isArray(e.advisories) || e.advisories.length === 0 || !e.advisories.every((a) => typeof a === "string" && a.trim())) {
        errors.push(`${label}: advisories must be a non-empty array of advisory ids`);
      } else {
        advisories = [...new Set(e.advisories.map((a) => a.trim().toUpperCase()))];
      }
    }
    if (!e.advisory && e.advisories === undefined) errors.push(`${label}: needs an "advisory" id or an "advisories" list`);
    let versions = null;
    if (!Array.isArray(e.versions) || e.versions.length === 0 || !e.versions.every((v) => typeof v === "string")) {
      errors.push(`${label}: versions must be a non-empty array of the exact installed versions`);
    } else if (!e.versions.every((v) => EXACT_VERSION.test(v))) {
      errors.push(`${label}: versions must be exact (1.2.3), not a range`);
    } else {
      versions = [...new Set(e.versions)];
    }
    if (!e.reason || !String(e.reason).trim()) errors.push(`${label}: needs a reason`);
    if (e.scope !== "runtime" && e.scope !== "build") errors.push(`${label}: scope must be "runtime" or "build"`);
    if (!DATE.test(String(e.expires || "")) || Number.isNaN(Date.parse(`${e.expires}T00:00:00Z`))) {
      errors.push(`${label}: expires must be a YYYY-MM-DD date`);
    } else if (e.expires > HARD_EXPIRY) {
      errors.push(`${label}: expires ${e.expires} is after the hard cap ${HARD_EXPIRY}`);
    }
    let nodes = null;
    if (e.nodes !== undefined) {
      if (!Array.isArray(e.nodes) || e.nodes.length === 0 || !e.nodes.every((n) => typeof n === "string" && n.trim())) {
        errors.push(`${label}: nodes must be a non-empty array of install paths`);
      } else {
        nodes = e.nodes.map((n) => n.trim());
      }
    }
    exceptions.push({
      advisory: e.advisory ? String(e.advisory).toUpperCase() : null,
      package: e.package ? String(e.package) : null,
      advisories,
      versions,
      reason: String(e.reason || ""),
      scope: e.scope,
      expires: String(e.expires || ""),
      nodes,
    });
  });
  return { exceptions, errors };
}

// An entry covers an advisory only when the package, the advisory id and the installed
// version all match. The version is the lock's version at every place npm audit says the
// package is installed: one copy at a version the entry does not list, an install path the
// lock has no version for, or a report that names no location is not covered, and fails the
// gate until it is reviewed on its own. An entry with `nodes` also needs every install path
// to be on that list.
function sameFinding(exception, advisory) {
  if (!exception.package || exception.package !== advisory.package) return false;
  const ids = [...(exception.advisories || []), ...(exception.advisory ? [exception.advisory] : [])];
  return ids.includes(advisory.id);
}

function scopeProblem(exception, advisory) {
  const where = advisory.nodes || [];
  if (where.length === 0) return "the report names no install path, so the installed version cannot be checked";
  if (exception.nodes) {
    const off = where.filter((n) => !exception.nodes.includes(n));
    if (off.length) return `installed at ${off.join(", ")}, which the exception does not cover`;
  }
  const have = advisory.versions || [];
  const bad = where.filter((n, i) => !have[i] || !(exception.versions || []).includes(have[i]));
  if (bad.length) {
    const seen = bad.map((n) => `${n}@${have[where.indexOf(n)] || "unknown"}`).join(", ");
    return `installed ${seen}, but the exception covers only ${(exception.versions || []).join(", ")}`;
  }
  return null;
}

function matches(exception, advisory) {
  return sameFinding(exception, advisory) && scopeProblem(exception, advisory) === null;
}

/** Decide the gate. `today` is YYYY-MM-DD. */
export function evaluate(advisories, exceptions, today) {
  const failures = [];
  const accepted = [];
  const used = new Set();
  let ungated = 0;
  for (const adv of advisories) {
    if (!GATED.has(adv.severity)) {
      ungated += 1;
      continue;
    }
    const hits = exceptions.filter((e) => matches(e, adv));
    const live = hits.find((e) => e.expires >= today);
    if (live) {
      used.add(live);
      accepted.push({ advisory: adv, exception: live });
    } else if (hits.length) {
      hits.forEach((h) => used.add(h));
      failures.push({ advisory: adv, why: `its exception expired on ${hits[0].expires}; re-review it` });
    } else {
      const near = exceptions.find((e) => sameFinding(e, adv));
      failures.push({
        advisory: adv,
        why: near ? `an exception names it, but ${scopeProblem(near, adv)}; re-review it` : "no exception listed",
      });
    }
  }
  const unused = exceptions.filter((e) => !used.has(e) && !advisories.some((a) => matches(e, a)));
  // Ids on an `advisories` list that npm audit no longer reports: they are stale and should be dropped.
  const unusedIds = exceptions
    .flatMap((e) => (e.advisories || []).filter((id) => !advisories.some((a) => a.id === id)))
    .sort();
  return { failures, accepted, unused, unusedIds, ungated };
}

function runAudit(appDir) {
  const result = spawnSync("npm", ["audit", "--omit=dev", "--json"], {
    cwd: appDir,
    encoding: "utf8",
    shell: process.platform === "win32",
    maxBuffer: 64 * 1024 * 1024,
  });
  // npm exits non-zero when it finds anything; the JSON is still on stdout.
  try {
    const report = JSON.parse(result.stdout);
    if (report && report.error) throw new Error(report.error.summary || report.error.code || "npm audit error");
    return report;
  } catch (err) {
    throw new Error(`npm audit gave no usable JSON in ${appDir}: ${err.message}\n${result.stderr || ""}`);
  }
}

function today() {
  return new Date().toISOString().slice(0, 10);
}

export function main(argv) {
  const app = argv[0];
  if (!APPS.includes(app)) {
    console.error(`usage: node scripts/npm_audit_gate.mjs <${APPS.join("|")}> [--audit-json file] [--lock package-lock.json] [--today YYYY-MM-DD]`);
    return 2;
  }
  const flag = (name) => {
    const i = argv.indexOf(name);
    return i >= 0 ? argv[i + 1] : undefined;
  };
  const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
  const appDir = path.join(root, app);
  const exceptionsPath = path.join(appDir, "npm-audit-exceptions.json");

  let doc;
  try {
    doc = JSON.parse(fs.readFileSync(exceptionsPath, "utf8"));
  } catch (err) {
    console.error(`${app}: cannot read ${exceptionsPath}: ${err.message}`);
    return 1;
  }
  const { exceptions, errors } = loadExceptions(doc);
  if (errors.length) {
    console.error(`${app}: npm-audit-exceptions.json is invalid:`);
    errors.forEach((e) => console.error(`  - ${e}`));
    return 1;
  }

  // The lock is where installed versions come from; a gate that cannot read it cannot check scope.
  let lock;
  const lockPath = flag("--lock") || path.join(appDir, "package-lock.json");
  try {
    lock = JSON.parse(fs.readFileSync(lockPath, "utf8"));
  } catch (err) {
    console.error(`${app}: cannot read ${lockPath}: ${err.message}`);
    return 1;
  }

  let report;
  try {
    const file = flag("--audit-json");
    report = file ? JSON.parse(fs.readFileSync(file, "utf8")) : runAudit(appDir);
  } catch (err) {
    console.error(`${app}: ${err.message}`);
    return 1;
  }

  const advisories = parseAdvisories(report, lock);
  const verdict = evaluate(advisories, exceptions, flag("--today") || today());

  for (const { advisory: a, exception: e } of verdict.accepted) {
    console.log(`excepted [${e.scope}] ${a.severity} ${a.id} ${a.package} until ${e.expires}: ${e.reason}`);
  }
  for (const e of verdict.unused) {
    console.log(`note: exception ${e.advisory || e.package} matches nothing now; remove it`);
  }
  for (const id of verdict.unusedIds) {
    console.log(`note: exception id ${id} is no longer reported; remove it from its advisories list`);
  }
  if (verdict.ungated) console.log(`${verdict.ungated} moderate or low advisory(ies) not gated`);
  if (verdict.failures.length) {
    for (const { advisory: a, why } of verdict.failures) {
      console.error(`FAIL ${a.severity} ${a.id} ${a.package} (${a.range}): ${a.title} -- ${why}`);
    }
    console.error(`${app}: ${verdict.failures.length} high or critical advisory(ies) need a fix or a reviewed exception in ${app}/npm-audit-exceptions.json`);
    return 1;
  }
  console.log(`npm audit gate OK (${app}): no high or critical advisory outside the unexpired exception list.`);
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exit(main(process.argv.slice(2)));
}
