// Read a request body with a byte cap, counted on the bytes actually read.
//
// `req.text()` is unbounded: a chunked body has no Content-Length and a client
// can misstate one. The room routes carry small JSON (4 KB), so the BFF reads
// the stream itself, cancels it at the first byte past the limit and answers 413
// without forwarding anything (Sentinel S1; the API has the same cap behind it).

export const BODY_LIMIT = 4096;

export type CappedBody = { ok: true; text: string } | { ok: false; reason: "too_large" };

export async function readCappedBody(
  req: { headers: { get(name: string): string | null }; body: ReadableStream<Uint8Array> | null },
  limit: number = BODY_LIMIT,
): Promise<CappedBody> {
  // A declared length over the limit is refused before reading; a declared
  // length under it proves nothing, so the bytes are counted regardless.
  const declared = Number(req.headers.get("content-length"));
  if (Number.isFinite(declared) && declared > limit) return { ok: false, reason: "too_large" };
  if (req.body === null) return { ok: true, text: "" };
  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > limit) {
      await reader.cancel().catch(() => {});
      return { ok: false, reason: "too_large" };
    }
    chunks.push(value);
  }
  const all = new Uint8Array(total);
  let at = 0;
  for (const c of chunks) {
    all.set(c, at);
    at += c.byteLength;
  }
  return { ok: true, text: new TextDecoder().decode(all) };
}
