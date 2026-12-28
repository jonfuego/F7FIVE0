// node:test: the pure room sync logic against the shared vectors
// (docs/room-sync-vectors.json, the same file the backend reads), plus built-in
// mutants that must FAIL those vectors (spec Range B negative controls).
//
// Run: node --test lib/room-sync.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  driftAction,
  driftLoopActive,
  estimateOffset,
  expectedPositionMs,
  revAction,
  shouldSendReport,
  smoothOffset,
  SyncReporter,
  type DriftAction,
  type DriftCtx,
  type OffsetSample,
  type RoomClockState,
} from "./room-sync.ts";

type Vectors = {
  position_at: { name: string; state: RoomClockState; t: number; expect: number }[];
  estimate_offset: { name: string; samples: { rtt_ms: number; offset_ms: number }[]; expect: number | null }[];
  smooth_offset: { name: string; prev: number | null; next: number; expect: number }[];
  drift_action: {
    name: string;
    drift_ms: number;
    ctx: { nudging: boolean; in_grace: boolean };
    expect: { kind: string; rate?: number };
  }[];
  reporter: { name: string; steps: Record<string, unknown>[] }[];
};

const V: Vectors = JSON.parse(
  readFileSync(new URL("../../docs/room-sync-vectors.json", import.meta.url), "utf8"),
);

function checkPosition(fn: (s: RoomClockState, t: number) => number): string[] {
  const bad: string[] = [];
  for (const v of V.position_at) {
    const got = fn(v.state, v.t);
    if (got !== v.expect) bad.push(`${v.name}: got ${got}, want ${v.expect}`);
  }
  return bad;
}

function sameAction(got: DriftAction, want: { kind: string; rate?: number }): boolean {
  if (got.kind !== want.kind) return false;
  if (want.rate === undefined) return true;
  return got.kind === "rate" && Math.abs(got.rate - want.rate) < 1e-9;
}

function checkDrift(fn: (d: number, c: DriftCtx) => DriftAction): string[] {
  const bad: string[] = [];
  for (const v of V.drift_action) {
    const got = fn(v.drift_ms, { nudging: v.ctx.nudging, inGrace: v.ctx.in_grace });
    if (!sameAction(got, v.expect)) bad.push(`${v.name}: got ${JSON.stringify(got)}`);
  }
  return bad;
}

function checkOffset(fn: (s: OffsetSample[]) => number | null): string[] {
  const bad: string[] = [];
  for (const v of V.estimate_offset) {
    const got = fn(v.samples.map((s) => ({ rttMs: s.rtt_ms, offsetMs: s.offset_ms })));
    if (got !== v.expect) bad.push(`${v.name}: got ${got}, want ${v.expect}`);
  }
  return bad;
}

function checkReporter(): string[] {
  const bad: string[] = [];
  for (const sc of V.reporter) {
    const r = new SyncReporter();
    for (const step of sc.steps) {
      const t = step.t as number;
      switch (step.op) {
        case "waiting":
          r.setWaiting(step.value as boolean, t);
          break;
        case "begin_catch_up":
          r.beginCatchUp();
          break;
        case "sample":
          r.sample(step.drift_ms as number, t, step.since_transition_ms as number);
          break;
        case "state": {
          const got = r.state(t);
          if (got !== step.expect) bad.push(`${sc.name} @${t}: got ${got}, want ${step.expect}`);
          break;
        }
        default:
          throw new Error(`unknown op ${String(step.op)}`);
      }
    }
  }
  return bad;
}

test("vectors: expectedPositionMs matches position_at", () => {
  assert.deepEqual(checkPosition(expectedPositionMs), []);
});

test("vectors: estimateOffset, smoothOffset", () => {
  assert.deepEqual(checkOffset(estimateOffset), []);
  for (const v of V.smooth_offset) {
    assert.ok(Math.abs(smoothOffset(v.prev, v.next) - v.expect) < 1e-9, v.name);
  }
});

test("vectors: driftAction", () => {
  assert.deepEqual(checkDrift(driftAction), []);
});

test("vectors: SyncReporter (debounce, catch-up exemption)", () => {
  assert.deepEqual(checkReporter(), []);
});

// ---- negative controls: each mutant must fail the vectors ------------------------------

test("mutant: a driftAction that always seeks fails the vectors", () => {
  const alwaysSeek = (): DriftAction => ({ kind: "seek" });
  assert.notDeepEqual(checkDrift(alwaysSeek), []);
});

test("mutant: a driftAction without hysteresis fails the vectors", () => {
  const noHysteresis = (d: number, c: DriftCtx) => driftAction(d, { ...c, nudging: false });
  assert.notDeepEqual(checkDrift(noHysteresis), []);
});

test("mutant: a driftAction that ignores the post-seek grace fails the vectors", () => {
  const noGrace = (d: number, c: DriftCtx) => driftAction(d, { ...c, inGrace: false });
  assert.notDeepEqual(checkDrift(noGrace), []);
});

test("mutant: a position that ignores the scheduled start (LEAD) fails the vectors", () => {
  const ignoresLead = (s: RoomClockState, t: number) =>
    s.playing ? s.anchor_pos_ms + (t - s.anchor_server_ms) : s.anchor_pos_ms;
  assert.notDeepEqual(checkPosition(ignoresLead), []);
});

test("mutant: an offset estimate that takes the last sample fails the vectors", () => {
  const last = (s: OffsetSample[]) => (s.length ? s[s.length - 1].offsetMs : null);
  assert.notDeepEqual(checkOffset(last), []);
});

// ---- small pure helpers ------------------------------------------------------------------

test("driftLoopActive: never while paused, held, buffering or without a player", () => {
  const on = { playing: true, held: false, buffering: false, hasPlayer: true };
  assert.equal(driftLoopActive(on), true);
  assert.equal(driftLoopActive({ ...on, playing: false }), false);
  assert.equal(driftLoopActive({ ...on, held: true }), false);
  assert.equal(driftLoopActive({ ...on, buffering: true }), false);
  assert.equal(driftLoopActive({ ...on, hasPlayer: false }), false);
});

test("revAction: apply the next rev, ignore stale, snapshot on a gap or at start", () => {
  assert.equal(revAction(null, 1), "snapshot");
  assert.equal(revAction(4, 5), "apply");
  assert.equal(revAction(4, 4), "ignore");
  assert.equal(revAction(4, 2), "ignore");
  assert.equal(revAction(4, 7), "snapshot");
});

test("shouldSendReport: on change, and when an unchanged state goes stale", () => {
  assert.equal(shouldSendReport(null, "ready", 0), true);
  assert.equal(shouldSendReport({ state: "ready", atMs: 0 }, "ready", 1000), false);
  assert.equal(shouldSendReport({ state: "ready", atMs: 0 }, "buffering", 1000), true);
  assert.equal(shouldSendReport({ state: "ready", atMs: 0 }, "ready", 15000), true);
});
