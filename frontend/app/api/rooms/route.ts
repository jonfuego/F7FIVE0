// Root /api/rooms BFF (create a room). The [...path] catch-all only matches paths
// AFTER the slash, so the root needs its own cookie-to-Bearer hop. Only POST
// answers; the shared helper caps the body at 4 KB on the stream (413).
import { NextRequest } from "next/server";
import { backend } from "@/lib/api";
import { forwardRooms } from "@/lib/rooms-bff";

export const dynamic = "force-dynamic";

export async function POST(req: NextRequest): Promise<Response> {
  return forwardRooms(req, [], "POST", (path, init) => backend(path, { ...init, authed: true }));
}
