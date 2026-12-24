// The BFF side of GET /api/live (the SSE stream). The upstream URL is FIXED: the
// path is `${apiOrigin}/api/live` and the only thing ever copied from the
// browser's request is `client_id`, and only when it is a UUID. The raw query
// string is never forwarded (Sentinel S8): an arbitrary `?` part from a
// cookie-authenticated browser must not steer an authenticated backend call.

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type LiveUpstream = { ok: true; url: string } | { ok: false; status: 422; detail: "invalid_client_id" };

/** The one upstream URL for a browser request. No `client_id` means none is sent
 * (the server treats it as optional); more than one, or one that is not a UUID,
 * is refused with 422 and nothing is forwarded. */
export function liveUpstreamUrl(apiOrigin: string, requestUrl: string): LiveUpstream {
  const base = `${apiOrigin}/api/live`;
  let ids: string[];
  try {
    ids = new URL(requestUrl, "http://localhost").searchParams.getAll("client_id");
  } catch {
    return { ok: false, status: 422, detail: "invalid_client_id" };
  }
  if (ids.length === 0) return { ok: true, url: base };
  if (ids.length > 1 || !UUID_RE.test(ids[0])) {
    return { ok: false, status: 422, detail: "invalid_client_id" };
  }
  return { ok: true, url: `${base}?client_id=${ids[0].toLowerCase()}` };
}

/** Open the upstream stream. `fetchImpl` is injectable for tests. */
export async function openLiveUpstream(opts: {
  apiOrigin: string;
  requestUrl: string;
  access: string | undefined;
  signal: AbortSignal;
  fetchImpl?: typeof fetch;
}): Promise<Response> {
  const target = liveUpstreamUrl(opts.apiOrigin, opts.requestUrl);
  if (!target.ok) {
    return new Response(JSON.stringify({ detail: target.detail }), {
      status: target.status,
      headers: { "content-type": "application/json" },
    });
  }
  const headers = new Headers();
  headers.set("accept", "text/event-stream");
  if (opts.access) headers.set("authorization", `Bearer ${opts.access}`);
  return (opts.fetchImpl ?? fetch)(target.url, {
    method: "GET",
    headers,
    // Abort the upstream fetch when the browser disconnects so the backend
    // generator is cancelled and the subscriber is dropped.
    signal: opts.signal,
    cache: "no-store",
    redirect: "manual",
  });
}
