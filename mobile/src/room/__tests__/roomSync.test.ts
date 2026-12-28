// The app's pure room sync logic against the shared vectors (docs/room-sync-vectors.json, the same
// file the backend and the web read), plus built-in mutants that must FAIL those vectors (spec Range C
// negative control: "roomSync with LEAD ignored fails the vectors").
import { readFileSync } from "fs";
import { join } from "path";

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
} from "../roomSync";
import * as S from "../roomSync";

type Vectors = {
  constants: Record<string, number>;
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

const VECTORS_PATH = join(__dirname, "..", "..", "..", "..", "docs", "room-sync-vectors.json");
const V: Vectors = JSON.parse(readFileSync(VECTORS_PATH, "utf8"));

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

describe("roomSync against the shared vectors", () => {
  it("has every section the app reads, with cases in each", () => {
    for (const k of ["position_at", "estimate_offset", "smooth_offset", "drift_action", "reporter"] as const) {
      expect((V[k] as unknown[]).length).toBeGreaterThan(0);
    }
  });

  it("uses the same constants as the vectors", () => {
    expect(S.LEAD_MS).toBe(V.constants.LEAD_MS);
    expect(S.TRANSITION_QUIET_MS).toBe(V.constants.TRANSITION_QUIET_MS);
  });

  it("expectedPositionMs matches position_at", () => {
    expect(checkPosition(expectedPositionMs)).toEqual([]);
  });

  it("estimateOffset and smoothOffset", () => {
    expect(checkOffset(estimateOffset)).toEqual([]);
    for (const v of V.smooth_offset) {
      expect(Math.abs(smoothOffset(v.prev, v.next) - v.expect)).toBeLessThan(1e-9);
    }
  });

  it("driftAction", () => {
    expect(checkDrift(driftAction)).toEqual([]);
  });

  it("SyncReporter (debounce, catch-up exemption)", () => {
    expect(checkReporter()).toEqual([]);
  });
});

describe("negative controls: each mutant fails the vectors", () => {
  it("a position that ignores the scheduled start (LEAD) fails", () => {
    const ignoresLead = (s: RoomClockState, t: number) =>
      s.playing ? s.anchor_pos_ms + (t - s.anchor_server_ms) : s.anchor_pos_ms;
    expect(checkPosition(ignoresLead)).not.toEqual([]);
  });

  it("a driftAction that always seeks fails", () => {
    expect(checkDrift(() => ({ kind: "seek" }))).not.toEqual([]);
  });

  it("a driftAction without hysteresis fails", () => {
    expect(checkDrift((d, c) => driftAction(d, { ...c, nudging: false }))).not.toEqual([]);
  });

  it("a driftAction that ignores the post-seek grace fails", () => {
    expect(checkDrift((d, c) => driftAction(d, { ...c, inGrace: false }))).not.toEqual([]);
  });

  it("an offset estimate that takes the last sample fails", () => {
    expect(checkOffset((s) => (s.length ? s[s.length - 1].offsetMs : null))).not.toEqual([]);
  });
});

describe("small pure helpers", () => {
  it("driftLoopActive: never while paused, held, buffering or without a player", () => {
    const on = { playing: true, held: false, buffering: false, hasPlayer: true };
    expect(driftLoopActive(on)).toBe(true);
    expect(driftLoopActive({ ...on, playing: false })).toBe(false);
    expect(driftLoopActive({ ...on, held: true })).toBe(false);
    expect(driftLoopActive({ ...on, buffering: true })).toBe(false);
    expect(driftLoopActive({ ...on, hasPlayer: false })).toBe(false);
  });

  it("revAction: apply the next rev, ignore stale, snapshot on a gap or at start", () => {
    expect(revAction(null, 1)).toBe("snapshot");
    expect(revAction(4, 5)).toBe("apply");
    expect(revAction(4, 4)).toBe("ignore");
    expect(revAction(4, 2)).toBe("ignore");
    expect(revAction(4, 7)).toBe("snapshot");
  });

  it("shouldSendReport: on change, and when an unchanged state goes stale", () => {
    expect(shouldSendReport(null, "ready", 0)).toBe(true);
    expect(shouldSendReport({ state: "ready", atMs: 0 }, "ready", 1000)).toBe(false);
    expect(shouldSendReport({ state: "ready", atMs: 0 }, "buffering", 1000)).toBe(true);
    expect(shouldSendReport({ state: "ready", atMs: 0 }, "ready", 15000)).toBe(true);
  });
});
