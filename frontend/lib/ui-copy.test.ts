// Jon's rule for UI copy: no explanatory callouts. This reads the sources, so
// it fails when one of the removed lines comes back.
//
//   - ui-copy-removed.fixture.json lists the first words of every explanatory
//     line that was deleted or moved to a tooltip, with the file it lived in.
//   - Every admin page header is title-only.
//   - A Tip is one short sentence, and what it wraps can take focus.
//   - What must stay (scan warnings, brake link, errors) is still there.
//
// Run: node --test frontend/lib/ui-copy.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const frontend = join(here, "..");
const repo = join(frontend, "..");

const ENTITIES: Record<string, string> = {
  "&apos;": "'", "&quot;": '"', "&ldquo;": '"', "&rdquo;": '"', "&rsaquo;": ">",
  "&amp;": "&", "&#123;": "{", "&#125;": "}", "&hellip;": "...",
};

function normalise(s: string): string {
  let out = s;
  for (const [k, v] of Object.entries(ENTITIES)) out = out.split(k).join(v);
  out = out.replace(/\{" "\}/g, " ");
  return out.replace(/\s+/g, " ").trim();
}

function read(rel: string): string {
  return readFileSync(join(repo, rel), "utf8");
}

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === ".next") continue;
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else if (/\.tsx$/.test(name)) out.push(p);
  }
  return out;
}

const fixture: { file: string; snippet: string }[] = JSON.parse(
  readFileSync(join(here, "ui-copy-removed.fixture.json"), "utf8"),
);

test("the fixture is not empty and every file in it exists", () => {
  assert.ok(fixture.length > 60, `only ${fixture.length} snippets`);
  for (const f of new Set(fixture.map((x) => x.file))) read(f);
});

test("no removed explanatory line is back", () => {
  const back: string[] = [];
  for (const { file, snippet } of fixture) {
    if (normalise(read(file)).includes(normalise(snippet))) back.push(`${file}: ${snippet}`);
  }
  assert.deepEqual(back, []);
});

test("every admin page header is title-only", () => {
  const pages = walk(join(frontend, "app")).filter((p) => /import \{ AdminPageHeader \}/.test(readFileSync(p, "utf8")));
  assert.ok(pages.length >= 12, `found ${pages.length} pages using AdminPageHeader`);
  for (const p of pages) {
    const src = readFileSync(p, "utf8");
    const all = src.match(/<AdminPageHeader\b/g) ?? [];
    const selfClosing = src.match(/<AdminPageHeader\b[^>]*\/>/g) ?? [];
    assert.equal(selfClosing.length, all.length, `${relative(repo, p)} has a header with children`);
  }
});

test("a Tip is one short sentence and a plain title wrapped in it can take focus", () => {
  const tips: { file: string; text: string; rest: string; after: string }[] = [];
  for (const p of walk(join(frontend, "app")).concat(walk(join(frontend, "components")))) {
    const src = readFileSync(p, "utf8");
    for (const m of src.matchAll(/<Tip\s+text="([^"]+)"([^>]*)>([\s\S]{0,120})/g)) {
      tips.push({ file: relative(repo, p), text: m[1], rest: m[2], after: m[3] });
    }
  }
  assert.ok(tips.length >= 8, `expected the tooltips Jon's rule left, found ${tips.length}`);
  for (const t of tips) {
    assert.ok(t.text.length <= 140, `${t.file}: tooltip too long (${t.text.length}): ${t.text}`);
    // One sentence: no full stop followed by another sentence.
    assert.doesNotMatch(t.text.replace(/\{[^}]*\}/g, ""), /[.!?]\s+[A-Z]/, `${t.file}: more than one sentence: ${t.text}`);
    if (/^\s*<h[1-6]\b/.test(t.after)) assert.match(t.rest, /focusable/, `${t.file}: a title in a Tip must be focusable: ${t.text}`);
  }
});

test("the Tip component shows on hover and on keyboard focus and describes its target", () => {
  const src = read("frontend/components/Tip.tsx");
  assert.match(src, /group-hover:block/);
  assert.match(src, /group-focus-within:block/);
  assert.match(src, /role="tooltip"/);
  assert.match(src, /aria-describedby=\{id\}/);
  assert.match(src, /tabIndex=\{focusable \? 0 : undefined\}/);
});

test("the two tooltips Jon restored on 12-19 are there, one sentence each, on a control that takes focus", () => {
  // Remote access: the prerequisite and the two caveats, on the method cards
  // (the radio inside the Tip makes them reachable from the keyboard).
  const remote = normalise(read("frontend/app/admin/RemoteAccessSection.tsx"));
  assert.match(remote, /import \{ Tip \} from "@\/components\/Tip"/);
  assert.match(remote, /<Tip text=\{m\.tip\}/);
  const tips = [...remote.matchAll(/tip: "([^"]+)"/g)].map((m) => m[1]);
  assert.equal(tips.length, 2, `expected a tip on the Tailscale and Cloudflare cards, got ${tips.length}`);
  const joined = tips.join(" ");
  assert.match(joined, /Cloudflare account/);
  assert.match(joined, /Funnel has a bandwidth limit/);
  assert.match(joined, /free plan terms discourage heavy video/);
  for (const t of tips) {
    assert.ok(t.length <= 140, `tooltip too long (${t.length}): ${t}`);
    assert.doesNotMatch(t, /[.!?]\s+[A-Z]/, `more than one sentence: ${t}`);
  }
  // Unreachable folders: the sentence is on the link to Library folders.
  const health = normalise(read("frontend/app/admin/library-health/page.tsx"));
  assert.match(
    health,
    /<Tip text="A network share needs a Windows sign-in for its server, and a drive letter needs a path mapping\.">\s*<Link href="\/admin\/library-folders"/,
  );
});

test("what must stay is still there", () => {
  const scans = read("frontend/app/admin/ScansSection.tsx");
  for (const keep of ["Show warnings", "Show the records", "Records left alone"]) {
    assert.ok(scans.includes(keep), `ScansSection lost: ${keep}`);
  }
  assert.ok(read("frontend/lib/scans-rows.ts").includes("See protected library folders"), "the brake link is a warning");
  assert.ok(scans.includes("ScheduledScanCountdown"), "the next-scan countdown is a status, not a callout");
  // A cleartext-style security notice and error text are not callouts.
  assert.ok(read("frontend/app/admin/LibraryFoldersSection.tsx").includes("stored encrypted on the server and never shown again"));
  assert.ok(read("frontend/app/admin/RemoteAccessSection.tsx").includes("open to the internet"));
  assert.ok(read("frontend/app/account/page.tsx").includes("signs you out everywhere"));
});
