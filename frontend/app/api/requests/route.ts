// Root /api/requests BFF. The catch-all [...path] route only matches paths
// AFTER the slash, so the create/list root needs its own cookie-to-Bearer hop.
import { NextRequest, NextResponse } from "next/server";
import { backend } from "@/lib/api";
import { parseJsonBody } from "@/lib/requests";

export const dynamic = "force-dynamic";

async function forward(req: NextRequest, method: "GET" | "POST"): Promise<NextResponse> {
  const text = method === "POST" ? await req.text() : "";
  const parsed = parseJsonBody(text);
  if (!parsed.ok) return NextResponse.json({ detail: "invalid_json" }, { status: 400 });
  const res = await backend("/api/requests" + req.nextUrl.search, {
    method, authed: true,
    body: parsed.body,
  });
  const payload = await res.text();
  return new NextResponse(payload, {
    status: res.status,
    headers: { "content-type": res.headers.get("content-type") ?? "application/json" },
  });
}

export async function GET(req: NextRequest): Promise<NextResponse> {
  return forward(req, "GET");
}

export async function POST(req: NextRequest): Promise<NextResponse> {
  return forward(req, "POST");
}
