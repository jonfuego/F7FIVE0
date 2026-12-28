// node:test: the local Play control a room member gets when the browser refuses
// play() (autoplay policy). It sits outside the room's transport rules: shown to
// any member, read-only or not, and it only starts the element.
//
// Run: node --import ./scripts/register-ts-loader.mjs --test lib/room-play-prompt.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { RoomPlayPrompt } from "../components/RoomPlayPrompt.tsx";

test("the prompt renders a Play button when play was refused, and nothing otherwise", () => {
  const on = renderToStaticMarkup(h(RoomPlayPrompt, { blocked: true, onPlay: () => {} }));
  assert.match(on, /<button[^>]*type="button"/);
  assert.match(on, /aria-label="Play"/);
  assert.match(on, /data-testid="room-play-prompt"/);
  assert.equal(renderToStaticMarkup(h(RoomPlayPrompt, { blocked: false, onPlay: () => {} })), "");
});

test("the watch page mounts the prompt for every room member, not behind the control rules", () => {
  const src = readFileSync(new URL("../app/watch/[mediaFileId]/page.tsx", import.meta.url), "utf8");
  const at = src.indexOf("<RoomPlayPrompt");
  assert.ok(at > 0, "the page renders <RoomPlayPrompt>");
  const line = src.slice(src.lastIndexOf("\n", at), src.indexOf("\n", at));
  assert.equal(/hasControl|roomTransport/.test(line), false, "not gated on control");
  assert.match(src, /playBlocked/);
  assert.match(src, /playLocal/);
});
