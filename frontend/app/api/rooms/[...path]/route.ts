// BFF catch-all for /api/rooms/*: swaps the httpOnly access cookie for the Bearer
// token the API expects and forwards to the rooms router (same path). The upstream
// path is rebuilt from validated segments, the body is read on the stream with a
// 4 KB cap (413, never forwarded), and only these methods answer. The tunnel must
// route ^/api/rooms(/.*)?$ to this Next server before the broad ^/api/.* rule
// (cloudflared/config.yml).
import { NextRequest } from "next/server";
import { backend } from "@/lib/api";
import { forwardRooms, type RoomsMethod } from "@/lib/rooms-bff";

export const dynamic = "force-dynamic";

type RouteContext = { params: Promise<{ path: string[] }> };

async function forward(req: NextRequest, ctx: RouteContext, method: RoomsMethod): Promise<Response> {
  const segments = (await ctx.params).path;
  return forwardRooms(req, segments, method, (path, init) => backend(path, { ...init, authed: true }));
}

export async function GET(req: NextRequest, ctx: RouteContext): Promise<Response> {
  return forward(req, ctx, "GET");
}

export async function POST(req: NextRequest, ctx: RouteContext): Promise<Response> {
  return forward(req, ctx, "POST");
}

export async function PATCH(req: NextRequest, ctx: RouteContext): Promise<Response> {
  return forward(req, ctx, "PATCH");
}

export async function DELETE(req: NextRequest, ctx: RouteContext): Promise<Response> {
  return forward(req, ctx, "DELETE");
}
