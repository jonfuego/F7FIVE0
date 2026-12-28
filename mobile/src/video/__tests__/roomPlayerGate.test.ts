// The pure rule behind Checker B-1 (roomPlayerGate.ts): in a room the player's own surfaces never
// produce a local seek or a local advance.
import { isLocalAction, skipButton, upNextAllowed, type PlayerRoomGate } from "../roomPlayerGate";

const intro = { kind: "intro", start_sec: 10, end_sec: 40 };
const credits = { kind: "credits", start_sec: 1000, end_sec: 1100 };
const LOCAL: PlayerRoomGate = { bound: false, hasControl: false };
const READONLY: PlayerRoomGate = { bound: true, hasControl: false };
const CONTROL: PlayerRoomGate = { bound: true, hasControl: true };
const opts = (o: Partial<{ hasNext: boolean; canAdvanceLocally: boolean; upNextShowing: boolean }> = {}) => ({
  hasNext: true,
  canAdvanceLocally: true,
  upNextShowing: false,
  ...o,
});

describe("upNextAllowed", () => {
  it("only outside a room (A7: no card and no countdown in a room)", () => {
    expect(upNextAllowed(LOCAL)).toBe(true);
    expect(upNextAllowed(READONLY)).toBe(false);
    expect(upNextAllowed(CONTROL)).toBe(false);
  });
});

describe("skipButton", () => {
  it("outside a room is unchanged: local seek past the intro, local advance at the credits", () => {
    expect(skipButton(intro, LOCAL, opts())).toEqual({ label: "Skip intro", action: { kind: "seek", sec: 40 } });
    expect(skipButton(credits, LOCAL, opts())).toEqual({ label: "Skip credits", action: { kind: "advance" } });
    expect(skipButton(credits, LOCAL, opts({ canAdvanceLocally: false }))).toEqual({ label: "Skip credits", action: { kind: "seek", sec: 1100 } });
    expect(skipButton(credits, LOCAL, opts({ upNextShowing: true }))).toBeNull();
    expect(skipButton(null, LOCAL, opts())).toBeNull();
  });

  it("without control nothing is rendered", () => {
    for (const m of [intro, credits]) {
      for (const o of [opts(), opts({ hasNext: false }), opts({ upNextShowing: true })]) expect(skipButton(m, READONLY, o)).toBeNull();
    }
  });

  it("with control every skip is a room command", () => {
    expect(skipButton(intro, CONTROL, opts())).toEqual({ label: "Skip intro", action: { kind: "roomSeek", sec: 40 } });
    expect(skipButton(credits, CONTROL, opts())).toEqual({ label: "Skip credits", action: { kind: "roomNext" } });
    expect(skipButton(credits, CONTROL, opts({ hasNext: false }))).toEqual({ label: "Skip credits", action: { kind: "roomSeek", sec: 1100 } });
  });

  it("no combination in a room yields a local action", () => {
    for (const gate of [READONLY, CONTROL]) {
      for (const m of [intro, credits, { kind: "recap", start_sec: 0, end_sec: 5 }]) {
        for (const hasNext of [true, false]) {
          for (const canAdvanceLocally of [true, false]) {
            for (const upNextShowing of [true, false]) {
              const b = skipButton(m, gate, { hasNext, canAdvanceLocally, upNextShowing });
              if (b) expect(isLocalAction(b.action)).toBe(false);
            }
          }
        }
      }
    }
  });
});
