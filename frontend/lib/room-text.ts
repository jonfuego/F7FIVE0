// Text cleaning for everything a room shows to other people. Mirror of the
// server's services/room_text.py (clean_label): the server cleans first, this is
// the second layer, so a name or title that reaches the screen through any other
// path (a cached snapshot, a hand-built event) is still plain, short text.
//
// Display names are self-service and media titles come from file names, so both
// can carry anything. Components render the result as React text nodes only.

export const NAME_MAX = 64;
export const TITLE_MAX = 300;
export const NAME_FALLBACK = "Someone";
export const TITLE_FALLBACK = "Untitled";

// Bidi override and isolate characters, direction marks, zero-width characters
// and the byte-order mark. Same set as the server.
const STRIPPED = new Set<number>([
  0x202a, 0x202b, 0x202c, 0x202d, 0x202e,
  0x2066, 0x2067, 0x2068, 0x2069,
  0x200b, 0x200c, 0x200d, 0x2060, 0x200e, 0x200f, 0x061c, 0xfeff,
]);

function isControl(cp: number): boolean {
  return cp <= 0x1f || (cp >= 0x7f && cp <= 0x9f);
}

/** NFC, control characters removed (a newline too), bidi and zero-width
 * characters removed, whitespace runs collapsed to one space, trimmed, cut at
 * `max` code points. Empty after cleaning gives `fallback`. A non-string is
 * treated as empty. */
export function cleanLabel(text: unknown, max: number, fallback: string): string {
  if (typeof text !== "string") return fallback;
  let kept = "";
  for (const ch of text.normalize("NFC")) {
    const cp = ch.codePointAt(0) as number;
    if (STRIPPED.has(cp) || isControl(cp)) continue;
    kept += ch;
  }
  const collapsed = kept.split(/\s+/u).filter(Boolean).join(" ");
  const cut = Array.from(collapsed).slice(0, max).join("").trimEnd();
  return cut || fallback;
}

export function cleanName(text: unknown): string {
  return cleanLabel(text, NAME_MAX, NAME_FALLBACK);
}

export function cleanTitle(text: unknown): string {
  return cleanLabel(text, TITLE_MAX, TITLE_FALLBACK);
}
