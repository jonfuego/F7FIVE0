"""Text cleaning for everything a room shows to other people (spec section 7).

`display_name` is self-service (the profile update accepts any string) and media
titles come from file names and metadata. Both now render on other people's
screens, so every room serializer and every `watch_rooms.title` write passes the
text through `clean_label`. The stored profile value is not changed. Clients
still render text as text; this is the second layer, not the first.
"""
from __future__ import annotations

import unicodedata

# Bidi override and isolate characters (U+202A-202E, U+2066-2069) plus the marks
# that flip direction without a visible glyph (LRM, RLM, ALM), and zero-width
# characters (U+200B-200D, U+2060) plus the byte-order mark used as a
# zero-width no-break space (U+FEFF). A ZWJ inside an emoji sequence goes too:
# the sequence degrades to its parts, which is the safe direction.
_STRIPPED = frozenset(
    list(range(0x202A, 0x202F))
    + list(range(0x2066, 0x206A))
    + [0x200B, 0x200C, 0x200D, 0x2060, 0x200E, 0x200F, 0x061C, 0xFEFF]
)

NAME_MAX = 64
TITLE_MAX = 300
NAME_FALLBACK = "Someone"
TITLE_FALLBACK = "Untitled"


def _is_control(ch: str) -> bool:
    return unicodedata.category(ch) == "Cc"


def clean_label(text: object, max_len: int, fallback: str) -> str:
    """NFC, every control character (LF included) removed, bidi override and
    isolate and zero-width characters removed, whitespace runs collapsed to one
    space, trimmed, cut at `max_len` code points. Empty after cleaning gives
    `fallback`. A non-string (None, a number) is treated as empty."""
    if not isinstance(text, str):
        return fallback
    s = unicodedata.normalize("NFC", text)
    s = "".join(ch for ch in s if ord(ch) not in _STRIPPED and not _is_control(ch))
    s = " ".join(s.split())
    s = s[:max_len].rstrip()
    return s or fallback


def clean_name(text: object) -> str:
    """A person's display name for another person's screen."""
    return clean_label(text, NAME_MAX, NAME_FALLBACK)


def clean_title(text: object) -> str:
    """A media title for an invite or a room header."""
    return clean_label(text, TITLE_MAX, TITLE_FALLBACK)
