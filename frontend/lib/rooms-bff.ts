// The BFF side of /api/rooms: one function both route files call, so the rules
// (method list, fixed upstream path, 4 KB body read on the stream, JSON parse
// failure = 400) live in one place and node:test can drive them with a fake
// upstream. The route files only hand over `backend` (cookie to Bearer).

import { BODY_LIMIT, readCappedBody } from "./body-cap.ts";

export const ROOMS_METHODS = ["GET", "POST", "PATCH", "DELETE"] as const;
export type RoomsMethod = (typeof ROOMS_METHODS)[number];

export type RoomsUpstream = (
  path: string,
  init: { method: string; body?: unknown },
) => Promise<Response>;

// Path pieces are ids and words (UUIDs, `join`, `members`, `commands` ...).
const SEGMENT_RE = /^[A-Za-z0-9_-]{1,64}$/;
// The only query keys a room route reads (`/people`, `/messages`).
const QUERY_KEYS = ["media_file_id", "after_seq", "limit"] as const;

function json(status: number, detail: string): Response {
  return new Response(JSON.stringify({ detail }), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function upstreamPath(segments: readonly string[], search: URLSearchParams, method: string): string | null {
  if (!segments.every((s) => SEGMENT_RE.test(s))) return null;
  const base = ["/api/rooms", ...segments].join("/");
  if (method !== "GET") return base;
  const q = new URLSearchParams();
  for (const key of QUERY_KEYS) {
    const v = search.get(key);
    if (v !== null) q.set(key, v);
  }
  const qs = q.toString();
  return qs ? `${base}?${qs}` : base;
}

export async function forwardRooms(
  req: Request,
  segments: readonly string[],
  method: RoomsMethod,
  upstream: RoomsUpstream,
): Promise<Response> {
  const path = upstreamPath(segments, new URL(req.url).searchParams, method);
  if (path === null) return json(404, "not_found");

  let body: unknown;
  if (method === "POST" || method === "PATCH") {
    const read = await readCappedBody(req, BODY_LIMIT);
    if (!read.ok) return json(413, "body_too_large");
    if (read.text.length > 0) {
      try {
        body = JSON.parse(read.text);
      } catch {
        return json(400, "invalid_json");
      }
    }
  }

  const res = await upstream(path, { method, body });
  if (res.status === 204) return new Response(null, { status: 204 });
  return new Response(await res.text(), {
    status: res.status,
    headers: { "content-type": res.headers.get("content-type") ?? "application/json" },
  });
}
