// node:test coverage for the live-channel web client: there is no client-to-server
// publish path (POST /api/live/command was removed).
//
// Run: node --test frontend/lib/live.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { LiveChannel } from "./live.ts";

test("LiveChannel has no send()", () => {
  const ch = new LiveChannel({ eventSourceFactory: () => { throw new Error("not opened"); } });
  assert.equal((ch as unknown as { send?: unknown }).send, undefined);
});

test("live.ts no longer mentions the command route, and its BFF route is gone", () => {
  const src = readFileSync(new URL("./live.ts", import.meta.url), "utf8");
  assert.equal(src.includes("/api/live/command"), false);
  assert.equal(existsSync(new URL("../app/api/live/command/route.ts", import.meta.url)), false);
});
