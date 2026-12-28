"use client";

// The browser side of the room audio engine: real <audio> elements (mounted in the document,
// hidden, so a background tab keeps playing), stream lookup through /api/stream/start, hls.js
// for transcoded audio, and the room store for the clock and the sync reports. The rules are
// in room-audio.ts (tested); this file only wires them to the page.

import type HlsType from "hls.js";
import { apiPost } from "./client-api.ts";
import { RoomAudioEngine, type AudioLike, type StreamInfo } from "./room-audio.ts";
import { roomStore } from "./room-store.ts";
import type { QueueItem } from "./rooms.ts";
import type { StreamStart } from "./types.ts";

export function createWebRoomAudio(cb: {
  onBlocked: (blocked: boolean) => void;
  onNowPlaying: (item: QueueItem | null) => void;
}): { engine: RoomAudioEngine; dispose: () => void } {
  const host = document.createElement("div");
  host.setAttribute("aria-hidden", "true");
  host.style.display = "none";
  document.body.appendChild(host);
  const hls = new WeakMap<object, HlsType>();

  const engine = new RoomAudioEngine({
    createAudio: () => {
      const el = document.createElement("audio");
      host.appendChild(el);
      return el as unknown as AudioLike;
    },
    resolveStream: async (mediaFileId): Promise<StreamInfo> => {
      const s = await apiPost<StreamStart>("/api/stream/start", { file_id: mediaFileId });
      return { url: s.url, mode: s.mode };
    },
    attach: (el, stream) => {
      const audio = el as unknown as HTMLAudioElement;
      if (stream.mode === "hls") {
        void import("hls.js").then(({ default: Hls }) => {
          if (Hls.isSupported()) {
            const h = new Hls({ maxBufferLength: 30, backBufferLength: 30, enableWorker: true });
            hls.set(el, h);
            h.loadSource(stream.url);
            h.attachMedia(audio);
          } else {
            audio.src = stream.url;
          }
        });
        return;
      }
      audio.src = stream.url;
      audio.load();
    },
    detach: (el) => {
      const h = hls.get(el);
      if (h) {
        h.destroy();
        hls.delete(el);
      }
      const audio = el as unknown as HTMLAudioElement;
      audio.removeAttribute("src");
      audio.load();
    },
    serverNow: () => roomStore.serverNow(),
    now: () => Date.now(),
    report: (r) => void roomStore.report(r),
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (id) => clearTimeout(id as ReturnType<typeof setTimeout>),
    setInterval: (fn, ms) => setInterval(fn, ms),
    clearInterval: (id) => clearInterval(id as ReturnType<typeof setInterval>),
    clockReady: () => roomStore.getState().offsetMs !== null,
    onPlayBlocked: cb.onBlocked,
    onNowPlaying: cb.onNowPlaying,
  });
  return { engine, dispose: () => host.remove() };
}
